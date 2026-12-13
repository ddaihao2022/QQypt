"""QQ 机器人 OpenAPI v2 接入层。

官方文档：
- 获取访问凭证：https://bot.q.qq.com/wiki/develop/api-v2/dev-prepare/access-token.html
- 接口调用与鉴权：https://bot.q.qq.com/wiki/develop/api-v2/dev-prepare/interface-framework/api-use.html
- 变更记录：https://bot.q.qq.com/wiki/develop/api-v2/changelog.html

四条容易踩错的硬约束，这里都处理掉了：

1. **域名统一**（2026-08-10 变更）：所有接口——包括取 token——都在 ``https://api.bot.qq.com``。
   老域名 ``api.sgroup.qq.com``、``bots.qq.com`` 只对存量应用有效，新接口只在新区。
2. **业务错误要看 body 的 code**：该接口失败时 HTTP 返回码仍是 200，
   必须解析响应体的 ``code``，既不能只看 HTTP 状态，也不能拿 ``message`` 判类型。
3. **回调鉴权（op=13）与推送验签都用 Ed25519**，密钥是 AppSecret 本身，绝不是 HMAC-SHA256。
4. **v2 群/单聊的被动回复**必须带 ``msg_id`` + 递增 ``msg_seq``，同一 ``msg_id`` 有次数上限。

token 接口的错误码（官方 access-token 文档）：
    100001 Too many requests        请求过频
    100007 appid invalid            AppID 无效，或机器人被封禁/已删除
    100016 invalid appid or secret  appId 与 clientSecret 和开放平台不一致
    10004  机器人不存在
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Optional

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.core.config import settings
from app.core.errors import explain, extract_code, is_token_error


class QQApiError(Exception):
    """QQ 开放平台返回的业务错误。"""

    def __init__(self, code: int, message: str, trace_id: str | None = None, status: int = 0):
        self.code = code
        self.message = message
        self.trace_id = trace_id
        self.status = status
        super().__init__(f"QQ API Error [{code}]: {message}")


class QQAuthError(QQApiError):
    """凭据无效 / token 获取失败。绑定时用它区分「填错密钥」和「接口抖动」。"""


# ---------------------------------------------------------------- 签名


class Ed25519Signer:
    """QQ 回调签名器。

    官方对 seed 的处理很特别（不是直接用 secret，也不是要求 secret 恰好 32 字节）：
    把 secret 不断重复，凑够 32 字节后截断。

        secret = "naOC0ocQE3shWLAfffVLB1rhYPG7"      (28 字节)
        seed   = "naOC0ocQE3shWLAfffVLB1rhYPG7naOC"  (32 字节)
    """

    def __init__(self, secret: str):
        if not secret:
            raise ValueError("AppSecret 为空，无法初始化签名器")
        seed = secret.encode()
        while len(seed) < 32:
            seed = seed * 2
        self.seed = seed[:32]
        self._private = Ed25519PrivateKey.from_private_bytes(self.seed)
        self._public = self._private.public_key()

    def sign_callback_auth(self, plain_token: str, event_ts: str) -> dict[str, str]:
        """回调地址校验（op=13）的应答体：签名对象是 ``event_ts + plain_token``。"""
        signature = self._private.sign(f"{event_ts}{plain_token}".encode())
        return {"plain_token": plain_token, "signature": signature.hex()}

    def sign_push(self, timestamp: str, body: bytes) -> str:
        """自签用：模拟 QQ 侧的推送签名，方便本地联调与测试。"""
        return self._private.sign(timestamp.encode() + body).hex()

    def verify_push(self, signature_hex: str, timestamp: str, body: bytes) -> bool:
        """校验真实事件推送：签名对象是 ``timestamp + raw_body``。"""
        if not signature_hex or not timestamp:
            return False
        try:
            sig = bytes.fromhex(signature_hex)
        except ValueError:
            return False
        # 官方要求：64 字节，且最高三位的检查位为 0
        if len(sig) != 64 or sig[63] & 224:
            return False
        try:
            self._public.verify(sig, timestamp.encode() + body)
            return True
        except InvalidSignature:
            return False


# ---------------------------------------------------------------- token 缓存

_token_cache: dict[str, tuple[str, float]] = {}
_token_locks: dict[str, asyncio.Lock] = {}


def _lock_for(appid: str) -> asyncio.Lock:
    lock = _token_locks.get(appid)
    if lock is None:
        lock = _token_locks[appid] = asyncio.Lock()
    return lock


def invalidate_token(appid: str) -> None:
    """重置密钥 / 换绑后清缓存。"""
    _token_cache.pop(appid, None)


# ---------------------------------------------------------------- 客户端

_shared_client: httpx.AsyncClient | None = None


def _client() -> httpx.AsyncClient:
    global _shared_client
    if _shared_client is None or _shared_client.is_closed:
        _shared_client = httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=5.0),
            limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
            # 默认不吃系统代理：本机开着 VPN/系统代理时，调 QQ 接口会被塞进代理里
            # 报 httpx.ConnectError，而不是 QQ 的 100007，排查起来极其误导
            trust_env=settings.HTTP_TRUST_ENV,
        )
    return _shared_client


async def shutdown_http() -> None:
    global _shared_client
    if _shared_client is not None and not _shared_client.is_closed:
        await _shared_client.aclose()
    _shared_client = None


class QQBotApi:
    """单个机器人实例的 API 客户端。用完不必手动关，HTTP 连接是全局复用的。"""

    def __init__(self, appid: str, secret: str, *, sandbox: bool = False):
        self.appid = appid
        self.secret = secret
        self.base_url = (
            settings.QQ_SANDBOX_API_BASE_URL if sandbox else settings.QQ_API_BASE_URL
        )

    # ------------------------------------------------------------ token

    async def access_token(self, *, force: bool = False) -> str:
        margin = settings.QQ_TOKEN_REFRESH_MARGIN

        cached = _token_cache.get(self.appid)
        if not force and cached and cached[1] - margin > time.time():
            return cached[0]

        async with _lock_for(self.appid):
            # 双检：等锁期间别的协程可能已经刷好了
            cached = _token_cache.get(self.appid)
            if not force and cached and cached[1] - margin > time.time():
                return cached[0]

            resp = await _client().post(
                settings.QQ_TOKEN_URL,
                json={"appId": self.appid, "clientSecret": self.secret},
            )
            try:
                data = resp.json() if resp.content else {}
            except ValueError:
                data = {}

            token = data.get("access_token")
            if not token:
                # 官方明确：该接口失败时 HTTP 仍可能是 200，要认 body 里的 code
                code = extract_code(data) or resp.status_code
                raise QQAuthError(
                    code=int(code),
                    message=explain(code, data.get("message") or ""),
                    trace_id=resp.headers.get("X-Tps-trace-ID") or data.get("trace_id"),
                    status=resp.status_code,
                )

            expires_in = int(data.get("expires_in") or 7200)
            _token_cache[self.appid] = (token, time.time() + expires_in)
            return token

    # ------------------------------------------------------------ 通用请求

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict | None = None,
        files: dict | None = None,
        data: dict | None = None,
        retry_on_auth: bool = True,
    ) -> Any:
        token = await self.access_token()
        headers = {"Authorization": f"QQBot {token}", "X-Union-Appid": self.appid}

        resp = await _client().request(
            method,
            f"{self.base_url}{path}",
            headers=headers,
            json=json,
            params=params,
            files=files,
            data=data,
        )

        if resp.status_code == 401 and retry_on_auth:
            # token 被提前作废（改密、被踢）时刷新一次再试
            await self.access_token(force=True)
            return await self.request(
                method, path, json=json, params=params, files=files, data=data,
                retry_on_auth=False,
            )

        try:
            payload = resp.json() if resp.content else {}
        except ValueError:
            payload = {}

        trace_id = resp.headers.get("X-Tps-trace-ID") or (
            payload.get("trace_id") if isinstance(payload, dict) else None
        )

        # 业务错误：HTTP 200 也可能是失败，必须看 err_code / code
        biz_code = extract_code(payload) if isinstance(payload, dict) else None
        if biz_code is not None:
            if is_token_error(biz_code) and retry_on_auth:
                await self.access_token(force=True)
                return await self.request(
                    method, path, json=json, params=params, files=files, data=data,
                    retry_on_auth=False,
                )
            raise QQApiError(
                code=biz_code,
                message=explain(biz_code, payload.get("message") or ""),
                trace_id=trace_id,
                status=resp.status_code,
            )

        if resp.status_code >= 400:
            raise QQApiError(
                code=resp.status_code,
                message=(payload.get("message") if isinstance(payload, dict) else None)
                or resp.text[:300]
                or "接口调用失败",
                trace_id=trace_id,
                status=resp.status_code,
            )

        if not isinstance(payload, dict):
            return {"raw": payload}
        return payload

    # ------------------------------------------------------------ 机器人自身

    async def get_me(self) -> dict:
        """机器人资料。绑定校验就靠它 —— 能取到说明 appid/secret 是对的。"""
        return await self.request("GET", "/users/@me")

    # ------------------------------------------------------------ 群消息

    async def send_group_message(
        self,
        group_openid: str,
        *,
        content: str | None = None,
        markdown: dict | None = None,
        ark: dict | None = None,
        keyboard: dict | None = None,
        media: dict | None = None,
        card: dict | None = None,
        message_reference: dict | None = None,
        msg_id: str | None = None,
        msg_seq: int = 1,
        event_id: str | None = None,
    ) -> dict:
        """发群消息。

        带 ``msg_id`` 是回复该消息（60 分钟内、默认 5 次）；
        带 ``event_id`` 是响应事件（仅 INTERACTION_CREATE / GROUP_ADD_ROBOT /
        GROUP_MSG_RECEIVE 支持）；都不带就是主动推送，受频控限制。
        """
        payload = self._build_message_payload(
            content=content,
            markdown=markdown,
            ark=ark,
            keyboard=keyboard,
            media=media,
            card=card,
            message_reference=message_reference,
            msg_id=msg_id,
            msg_seq=msg_seq,
        )
        if event_id:
            payload["event_id"] = event_id
        return await self.request("POST", f"/v2/groups/{group_openid}/messages", json=payload)

    # ------------------------------------------------------------ 单聊消息

    async def send_c2c_message(
        self,
        openid: str,
        *,
        content: str | None = None,
        markdown: dict | None = None,
        ark: dict | None = None,
        keyboard: dict | None = None,
        media: dict | None = None,
        card: dict | None = None,
        message_reference: dict | None = None,
        msg_id: str | None = None,
        msg_seq: int = 1,
        event_id: str | None = None,
        is_wakeup: bool = False,
    ) -> dict:
        """发单聊消息。

        ``is_wakeup=True`` 表示发「互动召回消息」，用于用户沉默后的召回
        （用户主动对话后 30 天内、每个周期 1 条）。
        """
        payload = self._build_message_payload(
            content=content,
            markdown=markdown,
            ark=ark,
            keyboard=keyboard,
            media=media,
            card=card,
            message_reference=message_reference,
            msg_id=msg_id,
            msg_seq=msg_seq,
        )
        if event_id:
            payload["event_id"] = event_id
        if is_wakeup:
            payload["is_wakeup"] = True
        return await self.request("POST", f"/v2/users/{openid}/messages", json=payload)

    # ------------------------------------------------------------ 流式单聊
    # 官方文档：POST /v2/users/{user_openid}/stream_messages（50 QPS）
    # **只有单聊支持**——群消息接口明确写了「不支持流式参数」。

    async def send_c2c_stream_message(
        self,
        openid: str,
        *,
        content: str,
        index: int = 0,
        stream_msg_id: str | None = None,
        input_state: int = 1,
        input_mode: str = "replace",
        content_type: str = "markdown",
        msg_id: str | None = None,
        msg_seq: int = 1,
        event_id: str | None = None,
        is_wakeup: bool = False,
    ) -> dict:
        """发一片流式消息。

        规则（踩错就白干，这里写清楚）：

        - 首片**不带** ``stream_msg_id``，服务端在响应的 ``id`` 里给；
        - 后续分片带同一个 ``stream_msg_id``，``index`` 从 0 递增；
        - ``input_state``：1 = 生成中，10 = 生成结束。
          **结束片不发 10，用户侧会一直显示「生成中」**；
        - ``input_mode``：
          ``replace``（推荐）= ``content`` 是当前全量正文，以上次下发的前缀开头；
          ``append`` = 只发增量，由服务端拼接。
        """

        payload: dict[str, Any] = {
            "index": int(index),
            "content_type": content_type,
            "content_raw": content,
            "input_state": int(input_state),
            "input_mode": input_mode,
        }
        if stream_msg_id:
            payload["stream_msg_id"] = stream_msg_id
        if msg_id:
            payload["msg_id"] = msg_id
            payload["msg_seq"] = int(msg_seq)
        if event_id:
            payload["event_id"] = event_id
        if is_wakeup:
            payload["is_wakeup"] = True

        return await self.request(
            "POST", f"/v2/users/{openid}/stream_messages", json=payload
        )

    # ------------------------------------------------------------ 频道消息

    async def send_channel_message(
        channel_id: str,
        *,
        content: str | None = None,
        embed: dict | None = None,
        ark: dict | None = None,
        image: str | None = None,
        msg_id: str | None = None,
    ) -> dict:
        payload: dict[str, Any] = {}
        if content:
            payload["content"] = content
        if embed:
            payload["embed"] = embed
        if ark:
            payload["ark"] = ark
        if image:
            payload["image"] = image
        if msg_id:
            # 频道侧用 message_reference 表达「回复」
            payload["message_reference"] = {"message_id": msg_id, "ignore_get_message_error": True}
        return await self.request("POST", f"/channels/{channel_id}/messages", json=payload)

    # ------------------------------------------------------------ 富媒体

    #: file_type：1 图片 2 视频 3 语音 4 文件
    MEDIA_IMAGE, MEDIA_VIDEO, MEDIA_VOICE, MEDIA_FILE = 1, 2, 3, 4

    async def upload_media_by_url(
        self,
        *,
        scene: str,
        target_openid: str,
        file_type: int,
        url: str,
        srv_send_msg: bool = False,
    ) -> dict:
        """URL 上传：文件已在公网可访问时用这个，平台会自己下载转存。

        返回里带 ``file_info``，再发 ``msg_type=7`` 的消息即可。
        """
        path = (
            f"/v2/groups/{target_openid}/files"
            if scene == "group"
            else f"/v2/users/{target_openid}/files"
        )
        return await self.request(
            "POST",
            path,
            json={"file_type": file_type, "url": url, "srv_send_msg": srv_send_msg},
        )

    async def upload_media_by_chunks(
        self,
        *,
        scene: str,
        target_openid: str,
        file_type: int,
        file_bytes: bytes,
        file_name: str,
        srv_send_msg: bool = False,
    ) -> dict:
        """分片上传（官方推荐，本地文件走这条）。

        四步：upload_prepare → 逐片 PUT 预签名地址 → part_finish → 合并拿 file_info。
        注意单聊与群聊的上传通道互相隔离，不能混用。
        """
        import hashlib

        id_key = "group_id" if scene == "group" else "user_id"
        base = f"/v2/groups/{target_openid}" if scene == "group" else f"/v2/users/{target_openid}"

        # md5_10m = 文件前 10002432 字节的 MD5，平台用它做秒传判断
        head = file_bytes[:10002432]
        md5_10m = hashlib.md5(head).hexdigest()

        prepare = await self.request(
            "POST",
            f"{base}/upload_prepare",
            json={
                "file_type": file_type,
                "file_size": len(file_bytes),
                "file_name": file_name,
                "md5_10m": md5_10m,
            },
        )
        upload_id = prepare.get("upload_id")
        block_size = int(prepare.get("block_size") or 5 * 1024 * 1024)
        parts = prepare.get("parts") or prepare.get("part_list") or []

        if not upload_id:
            raise QQApiError(0, f"预上传失败，未返回 upload_id（{id_key}）")

        # 没给预签名 URL 列表时按 block_size 顺序对齐
        for index, part in enumerate(parts):
            part_index = part.get("part_index", index + 1)
            presigned = part.get("presigned_url") or part.get("url")
            if not presigned:
                continue
            start = (part_index - 1) * block_size
            chunk = file_bytes[start:start + block_size]
            async with _client() as client:
                put = await client.put(presigned, content=chunk)
            if put.status_code >= 400:
                raise QQApiError(put.status_code, f"分片 {part_index} 上传失败")
            await self.request(
                "POST",
                f"{base}/upload_part_finish",
                json={"upload_id": upload_id, "part_index": part_index},
            )

        return await self.request(
            "POST",
            f"{base}/files",
            json={"upload_id": upload_id, "srv_send_msg": srv_send_msg},
        )

    async def upload_group_media(
        self,
        group_openid: str,
        *,
        file_type: int,
        url: str | None = None,
        file_bytes: bytes | None = None,
        file_name: str | None = None,
        srv_send_msg: bool = False,
    ) -> dict:
        """上传群聊富媒体，返回 ``file_info``（发消息时塞进 media）。"""
        if url:
            return await self.upload_media_by_url(
                scene="group", target_openid=group_openid,
                file_type=file_type, url=url, srv_send_msg=srv_send_msg,
            )
        if file_bytes is None:
            raise ValueError("url 与 file_bytes 至少给一个")
        return await self.upload_media_by_chunks(
            scene="group", target_openid=group_openid, file_type=file_type,
            file_bytes=file_bytes, file_name=file_name or "file", srv_send_msg=srv_send_msg,
        )

    async def upload_c2c_media(
        self,
        openid: str,
        *,
        file_type: int,
        url: str | None = None,
        file_bytes: bytes | None = None,
        file_name: str | None = None,
        srv_send_msg: bool = False,
    ) -> dict:
        if url:
            return await self.upload_media_by_url(
                scene="c2c", target_openid=openid,
                file_type=file_type, url=url, srv_send_msg=srv_send_msg,
            )
        if file_bytes is None:
            raise ValueError("url 与 file_bytes 至少给一个")
        return await self.upload_media_by_chunks(
            scene="c2c", target_openid=openid, file_type=file_type,
            file_bytes=file_bytes, file_name=file_name or "file", srv_send_msg=srv_send_msg,
        )

    # ------------------------------------------------------------ 消息撤回

    async def recall_group_message(self, group_openid: str, message_id: str) -> dict:
        """撤回群消息（仅自己发的、2 分钟内有效）。"""
        return await self.request("DELETE", f"/v2/groups/{group_openid}/messages/{message_id}")

    async def recall_c2c_message(self, openid: str, message_id: str) -> dict:
        return await self.request("DELETE", f"/v2/users/{openid}/messages/{message_id}")

    # ------------------------------------------------------------ 用户

    async def get_user_info(self, openid: str) -> dict:
        """2026-11-16 新增：获取用户基本信息。"""
        return await self.request("GET", f"/v2/users/{openid}/info")

    # ------------------------------------------------------------ 群信息与管理
    # 这些是 2026-08 ~ 2026-11 陆续开放的能力，路径按 v2 惯例封装；
    # 官方若调整只改这一层，上层调用不受影响。

    async def get_group_info(self, group_openid: str) -> dict:
        return await self.request("GET", f"/v2/groups/{group_openid}/info")

    async def list_group_members(
        self, group_openid: str, *, limit: int = 100, offset: int = 0
    ) -> dict:
        """群成员列表。"""
        return await self.request(
            "GET",
            f"/v2/groups/{group_openid}/members",
            params={"limit": limit, "offset": offset},
        )

    async def get_group_member(self, group_openid: str, member_openid: str) -> dict:
        return await self.request(
            "GET", f"/v2/groups/{group_openid}/members/{member_openid}"
        )

    async def remove_group_members(
        self, group_openid: str, member_openids: list[str], *, reject_future: bool = False
    ) -> dict:
        """批量移除群成员。"""
        return await self.request(
            "DELETE",
            f"/v2/groups/{group_openid}/members",
            json={"members": member_openids, "reject_future_requests": reject_future},
        )

    async def get_group_blacklist(self, group_openid: str, *, limit: int = 100) -> dict:
        return await self.request(
            "GET", f"/v2/groups/{group_openid}/blacklist", params={"limit": limit}
        )

    async def update_group_blacklist(
        self, group_openid: str, member_openids: list[str], *, remove: bool = False
    ) -> dict:
        method = "DELETE" if remove else "POST"
        return await self.request(
            method, f"/v2/groups/{group_openid}/blacklist",
            json={"members": member_openids},
        )

    async def set_member_mute(
        self, group_openid: str, member_openid: str, mute_seconds: int
    ) -> dict:
        """群禁言：0 秒表示解除。"""
        return await self.request(
            "POST",
            f"/v2/groups/{group_openid}/restrict_chat_setting",
            json={"members": [{"member_openid": member_openid, "mute_seconds": mute_seconds}]},
        )

    async def get_member_mute(self, group_openid: str, member_openid: str) -> dict:
        return await self.request(
            "GET", f"/v2/groups/{group_openid}/members/{member_openid}/restrict"
        )

    async def list_join_requests(
        self, group_openid: str, *, limit: int = 20, cursor: str | None = None
    ) -> dict:
        params: dict[str, Any] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        return await self.request(
            "GET", f"/v2/groups/{group_openid}/join_requests", params=params
        )

    async def approve_join_request(
        self,
        group_openid: str,
        join_request_id: str,
        *,
        approve: bool = True,
        reason: str = "",
    ) -> dict:
        """审批入群申请；``GROUP_JOIN_REQUEST`` 事件里的 join_request_id 直接用。"""
        return await self.request(
            "POST",
            f"/v2/groups/{group_openid}/join_requests/{join_request_id}/approve",
            json={"approve": approve, "reason": reason},
        )

    # ------------------------------------------------------------ 互动（按钮）

    async def respond_interaction(
        self,
        interaction_id: str,
        *,
        code: int = 0,
        message: str = "",
        data: dict | None = None,
    ) -> dict:
        """回应互动事件。

        只有 ``type=11``（消息按钮）和 ``type=12``（快捷菜单）必须回应，
        且 **3 秒内**要调，否则用户侧一直转圈；同一个 interaction_id 只能回一次。
        其他类型（消息反馈、清空会话、故事集、切换模型、授权）不需要调用。
        """
        payload: dict[str, Any] = {"code": code}
        if message:
            payload["message"] = message
        if data:
            payload["data"] = data
        return await self.request("PUT", f"/interactions/{interaction_id}", json=payload)

    # ------------------------------------------------------------ 素材管理（Markdown 图片）

    async def prepare_media_image(
        self,
        *,
        file_name: str,
        file_size: int,
        content_type: str,
        md5: str,
        sha1: str,
    ) -> dict:
        """申请 Markdown 图片上传，返回 presigned_url / upload_id。"""
        return await self.request(
            "POST",
            "/v2/media-images/prepare",
            json={
                "file_name": file_name,
                "file_size": file_size,
                "content_type": content_type,
                "md5": md5,
                "sha1": sha1,
            },
        )

    async def complete_media_image(self, upload_id: str, md5: str) -> dict:
        """完成上传，返回 ``url``（qqbot-media:// 引用）与 image_id。"""
        return await self.request(
            "POST", "/v2/media-images/complete", json={"upload_id": upload_id, "md5": md5}
        )

    async def upload_markdown_image(
        self, file_bytes: bytes, file_name: str, content_type: str
    ) -> dict:
        """一步上传 Markdown 图片：prepare → PUT → complete。

        图片 90 天滑动有效，单机器人上限 100 张。
        """
        import hashlib

        prepared = await self.prepare_media_image(
            file_name=file_name,
            file_size=len(file_bytes),
            content_type=content_type,
            md5=hashlib.md5(file_bytes).hexdigest(),
            sha1=hashlib.sha1(file_bytes).hexdigest(),
        )
        presigned = prepared.get("presigned_url")
        upload_id = prepared.get("upload_id")
        if not presigned or not upload_id:
            raise QQApiError(0, "素材上传 prepare 未返回必要字段")

        # Content-Type 必须与 prepare 声明完全一致，否则 COS 403
        async with _client() as client:
            put = await client.put(
                presigned, content=file_bytes, headers={"Content-Type": content_type}
            )
        if put.status_code >= 400:
            raise QQApiError(put.status_code, f"素材上传失败：{put.text[:200]}")

        etag = (put.headers.get("ETag") or "").strip('"') or hashlib.md5(file_bytes).hexdigest()
        return await self.complete_media_image(upload_id, etag)

    async def list_media_images(self, cursor: str | None = None) -> dict:
        params = {"cursor": cursor} if cursor else None
        return await self.request("GET", "/v2/media-images", params=params)

    async def delete_media_image(self, image_id: str) -> dict:
        return await self.request("DELETE", f"/v2/media-images/{image_id}/delete")

    # ------------------------------------------------------------ 内部

    @staticmethod
    def _build_message_payload(
        *,
        content: str | None,
        markdown: dict | None,
        ark: dict | None,
        keyboard: dict | None,
        media: dict | None,
        card: dict | None,
        message_reference: dict | None,
        msg_id: str | None,
        msg_seq: int,
    ) -> dict:
        """按官方优先级组装请求体。

        msg_type 取值（2026-11 文档）：
        0=纯文本(content)  2=Markdown(markdown)  7=富媒体(media)
        8=图文卡片(card)   3=ARK（仅频道侧有模板权限时可用，群/单聊不建议）
        """
        payload: dict[str, Any] = {}

        if media and media.get("file_info"):
            payload["msg_type"] = 7
            payload["media"] = media
        elif card:
            payload["msg_type"] = 8
            payload["card"] = card
        elif markdown:
            payload["msg_type"] = 2
            payload["markdown"] = markdown
            if keyboard:
                payload["keyboard"] = keyboard
        elif ark:
            payload["msg_type"] = 3
            payload["ark"] = ark
        else:
            payload["msg_type"] = 0
            payload["content"] = content or ""

        if message_reference:
            payload["message_reference"] = message_reference

        if msg_id:
            payload["msg_id"] = msg_id
            payload["msg_seq"] = msg_seq
        return payload


# ---------------------------------------------------------------- 绑定校验


async def verify_credentials(appid: str, secret: str) -> dict:
    """绑定机器人时的校验：拿不到资料就是密钥错了。

    返回 ``{"ok": bool, "bot": dict|None, "error": str|None}``，
    不抛异常，方便接口层直接翻译成人话提示。
    """
    if not appid or not secret:
        return {"ok": False, "bot": None, "error": "AppID 与 AppSecret 都必须填写"}
    try:
        api = QQBotApi(appid, secret)
        me = await api.get_me()
        return {
            "ok": True,
            "bot": {
                "appid": appid,
                "name": me.get("username") or me.get("nickname") or appid,
                "avatar": me.get("avatar") or "",
                "raw": me,
            },
            "error": None,
        }
    except QQAuthError as exc:
        # 把 QQ 的原始错误码带出去：用户拿 100016 去搜，比搜「凭据校验失败」有用得多
        return {
            "ok": False,
            "bot": None,
            "error": (
                f"凭据校验失败 [QQ {exc.code}] {exc.message}。"
                "请到开放平台核对 AppID 与 AppSecret；"
                "AppSecret 重置过的话旧值立即失效，要用新的"
            ),
        }
    except QQApiError as exc:
        return {"ok": False, "bot": None, "error": f"接口返回错误 [QQ {exc.code}] {exc.message}"}
    except ValueError as exc:
        return {"ok": False, "bot": None, "error": str(exc)}
    except (httpx.HTTPError, asyncio.TimeoutError) as exc:
        return {"ok": False, "bot": None, "error": f"网络异常：{exc}"}
