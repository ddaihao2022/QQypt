"""支付渠道抽象。

已实现两种：

- ``manual``：人工确认。下单后订单 ``pending``，管理员在后台点「确认到账」。
- ``yipay``：第三方易支付（epay V1，MD5 签名）。用户下单 → 跳转易支付收银台 →
  对方异步回调我们的 ``/api/v1/pay/yipay/notify`` → 验签通过即自动交付。

加新渠道只需要新写一个 Provider 并在 ``PROVIDERS`` 注册，业务层不用改。

### 易支付的签名规则（V1，踩过的坑都写在这）

1. 取**所有非空**参数，去掉 `sign`、`sign_type`；
2. 按参数名 **ASCII 升序**排序；
3. 拼成 `a=1&b=2`（**不要** urlencode，值里有中文也照原样拼）；
4. 末尾直接接上商户密钥（**不是** `&key=xxx`）；
5. MD5 后转小写。

回调同理，只是要先把参数从 query/form 里取出来，并且**忽略 `sign_type` 的算法差异**——
市面上绝大多数易支付站只支持 MD5，个别支持 RSA 的会另开文档，这里只做 MD5。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
from abc import ABC, abstractmethod
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException

from app.core.config import settings
from app.models.billing import Order

logger = logging.getLogger(__name__)

#: 易支付支持的通道名
YIPAY_CHANNELS = ("alipay", "wxpay", "qqpay")
_NOTIFY_PATH = "/api/v1/pay/yipay/notify"
_RETURN_PATH = "/api/v1/pay/yipay/return"


class PaymentProvider(ABC):
    key: str = ""
    label: str = ""
    #: 前端要不要「跳转外部收银台」
    redirect: bool = False

    @abstractmethod
    async def pay(self, order: Order, config: dict | None = None) -> dict[str, Any]:
        """发起支付。返回给前端的支付指引（跳转链接、二维码或纯提示）。"""

    async def verify(self, params: dict, config: dict | None = None) -> dict[str, Any]:
        """校验渠道回调，返回 {order_no, trade_no, amount}。默认不支持。"""
        raise HTTPException(status_code=400, detail=f"{self.label} 不支持回调校验")


# ---------------------------------------------------------------- 签名工具


def yipay_sign(params: dict, key: str) -> str:
    """按易支付 V1 规则算 MD5 签名。"""
    items = []
    for name in sorted(params):
        if name in ("sign", "sign_type"):
            continue
        value = params[name]
        if value is None or value == "":
            continue
        items.append(f"{name}={value}")
    raw = "&".join(items) + str(key or "")
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def yipay_verify(params: dict, key: str) -> bool:
    given = str(params.get("sign") or "").strip().lower()
    if not given:
        return False
    return yipay_sign(params, key) == given


# ---------------------------------------------------------------- V2（RSA）

def yipay_sign_payload(params: dict) -> str:
    """V2 的待签串：与 V1 同样的排序拼接，但**不追加密钥**。"""
    items = []
    for name in sorted(params):
        if name in ("sign", "sign_type"):
            continue
        value = params[name]
        if value is None or value == "":
            continue
        items.append(f"{name}={value}")
    return "&".join(items)


def _pem(public_key: str) -> bytes:
    """易支付后台给的是裸 base64（DER），转成 PEM 才能给 cryptography 用。"""
    text = (public_key or "").strip()
    if "BEGIN" in text:
        return text.encode()
    body = "".join(text.split())
    lines = [body[i : i + 64] for i in range(0, len(body), 64)]
    return ("-----BEGIN PUBLIC KEY-----\n" + "\n".join(lines) + "\n-----END PUBLIC KEY-----\n").encode()


def yipay_rsa_verify(params: dict, public_key: str) -> bool:
    """V2 回调验签：用平台的公钥验 RSA-SHA256（PKCS#1 v1.5）签名。"""
    signature = str(params.get("sign") or "").strip()
    if not signature or not (public_key or "").strip():
        return False
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        key = serialization.load_pem_public_key(_pem(public_key))
        key.verify(  # type: ignore[union-attr]
            base64.b64decode(signature),
            yipay_sign_payload(params).encode("utf-8"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        return True
    except Exception as exc:  # noqa: BLE001 - 验签失败一律 False，不区分原因
        logger.info("易支付 V2 验签失败：%s", exc)
        return False


def _pem_private(private_key: str) -> bytes:
    """商户私钥同样是裸 base64（PKCS#8 或 PKCS#1），转 PEM 给 cryptography 用。"""
    text = (private_key or "").strip()
    if "BEGIN" in text:
        return text.encode()
    body = "".join(text.split())
    lines = [body[i : i + 64] for i in range(0, len(body), 64)]
    return (
        "-----BEGIN PRIVATE KEY-----\n" + "\n".join(lines) + "\n-----END PRIVATE KEY-----\n"
    ).encode()


def yipay_rsa_sign(params: dict, private_key: str) -> str:
    """V2 请求签名：待签串同上，用商户私钥做 RSA-SHA256，结果 base64。"""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    key = serialization.load_pem_private_key(_pem_private(private_key), password=None)
    signature = key.sign(  # type: ignore[union-attr]
        yipay_sign_payload(params).encode("utf-8"),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    return base64.b64encode(signature).decode("ascii")


# ---------------------------------------------------------------- 人工确认


class ManualProvider(PaymentProvider):
    """人工确认：线下转账 / 微信收款码，管理员后台核对后点确认。"""

    key = "manual"
    label = "人工确认"

    async def pay(self, order: Order, config: dict | None = None) -> dict[str, Any]:
        return {
            "mode": "manual",
            "message": "订单已创建，请按平台提供的收款方式付款后联系管理员确认到账",
            "order_no": order.order_no,
            "amount": round(order.final_amount, 2),
        }


# ---------------------------------------------------------------- 易支付


class YipayProvider(PaymentProvider):
    key = "yipay"
    label = "易支付"
    redirect = True

    async def pay(self, order: Order, config: dict | None = None) -> dict[str, Any]:
        cfg = config or {}
        gateway = (cfg.get("gateway") or "").rstrip("/")
        pid = str(cfg.get("pid") or "")
        key = str(cfg.get("key") or "")
        channel = cfg.get("channel") or "alipay"

        if not gateway or not pid or not key:
            raise HTTPException(
                status_code=400,
                detail="易支付未配置：请在管理后台「系统配置」填写网关地址、商户 PID、商户密钥",
            )
        if channel not in YIPAY_CHANNELS:
            channel = "alipay"

        base = (cfg.get("public_base") or settings.PUBLIC_BASE_URL).rstrip("/")
        notify_url = cfg.get("notify_url") or f"{base}{_NOTIFY_PATH}"
        return_url = cfg.get("return_url") or f"{base}{_RETURN_PATH}"

        params = {
            "pid": pid,
            "type": channel,
            "out_trade_no": order.order_no,
            "notify_url": notify_url,
            "return_url": return_url,
            "name": (order.title or "商品")[:120],
            "money": f"{float(order.final_amount):.2f}",
            "sitename": cfg.get("sitename") or "QQ 机器人分发平台",
        }
        params["sign"] = yipay_sign(params, key)
        params["sign_type"] = "MD5"

        submit_path = (cfg.get("submit_path") or "/submit.php").strip()
        if not submit_path.startswith("/"):
            submit_path = "/" + submit_path
        pay_url = f"{gateway}{submit_path}?{urlencode(params)}"
        return {
            "mode": "redirect",
            "channel": channel,
            "message": "已生成支付链接，正在跳转收银台……若没有自动跳转请点下面按钮",
            "pay_url": pay_url,
            "qr_text": pay_url,
            "order_no": order.order_no,
            "amount": round(float(order.final_amount), 2),
        }

    async def create(
        self,
        order: Order,
        config: dict | None = None,
        client_ip: str | None = None,
    ) -> dict[str, Any]:
        """站内下单：直接向网关要「二维码 / 跳转链接」，不经过对方收银台页面。

        优先走 V2 ``/api/pay/create``（RSA 签名，需要商户私钥）；
        没配私钥时退回 V1 ``/mapi.php``（MD5 签名，只能拿到 qrcode/payurl）。

        返回值统一成：
            {provider, channel, mode(qrcode|jump), qr_text, pay_url, trade_no, ...}
        """
        cfg = config or {}
        gateway = (cfg.get("gateway") or "").rstrip("/")
        pid = str(cfg.get("pid") or "")
        key = str(cfg.get("key") or "")
        private_key = str(cfg.get("merchant_private_key") or "").strip()
        channel = cfg.get("channel") or "alipay"

        if not gateway or not pid or not (key or private_key):
            raise HTTPException(
                status_code=400,
                detail="易支付未配置：请在管理后台填写网关地址、商户 PID、商户密钥（或商户私钥）",
            )
        if channel not in YIPAY_CHANNELS:
            channel = "alipay"

        money = f"{float(order.final_amount):.2f}"
        base = (cfg.get("public_base") or settings.PUBLIC_BASE_URL).rstrip("/")
        notify_url = cfg.get("notify_url") or f"{base}{_NOTIFY_PATH}"
        return_url = cfg.get("return_url") or f"{base}{_RETURN_PATH}"
        # 网关要求「用户发起支付的 IP」，取真实客户端地址（nginx 会带 X-Forwarded-For）
        ip = (client_ip or "").strip() or "127.0.0.1"
        name = (order.title or "账户充值")[:120]

        timeout = httpx.Timeout(float(settings.YIPAY_API_TIMEOUT), connect=5.0)
        async with httpx.AsyncClient(timeout=timeout, trust_env=settings.HTTP_TRUST_ENV) as client:
            if private_key:
                path = settings.YIPAY_API_CREATE_PATH or "/api/pay/create"
                params: dict[str, Any] = {
                    "pid": pid,
                    "method": "web",
                    "device": "pc",
                    "type": channel,
                    "out_trade_no": order.order_no,
                    "notify_url": notify_url,
                    "return_url": return_url,
                    "name": name,
                    "money": money,
                    "clientip": ip,
                    "timestamp": str(int(time.time())),
                }
                params["sign"] = yipay_rsa_sign(params, private_key)
                params["sign_type"] = "RSA"
                try:
                    resp = await client.post(f"{gateway}{path}", data=params)
                    data = resp.json()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("易支付 V2 下单失败：%s", exc)
                    raise HTTPException(status_code=502, detail=f"支付网关无响应：{exc}") from exc

                if str(data.get("code")) != "0":
                    msg = data.get("msg") or data.get("message") or "未知错误"
                    logger.warning("易支付 V2 下单被拒：%s", data)
                    raise HTTPException(status_code=400, detail=f"支付网关拒绝下单：{msg}")

                trade_no = str(data.get("trade_no") or "")
                pay_type = str(data.get("pay_type") or "").lower()
                pay_info = str(data.get("pay_info") or "")
                if pay_type == "qrcode":
                    return self._pack(order, channel, "qrcode", qr_text=pay_info, trade_no=trade_no)
                if pay_type in ("jump", "html", "urlscheme"):
                    return self._pack(order, channel, "jump", pay_url=pay_info, trade_no=trade_no)
                raise HTTPException(
                    status_code=400,
                    detail=f"网关返回了暂不支持的支付类型：{pay_type or '空'}",
                )

            # ---- V1 兼容：mapi.php（MD5）----
            path = settings.YIPAY_MAPI_PATH or "/mapi.php"
            params = {
                "pid": pid,
                "type": channel,
                "out_trade_no": order.order_no,
                "notify_url": notify_url,
                "return_url": return_url,
                "name": name,
                "money": money,
                "clientip": ip,
                "device": "pc",
            }
            params["sign"] = yipay_sign(params, key)
            params["sign_type"] = "MD5"
            try:
                resp = await client.post(f"{gateway}{path}", data=params)
                data = resp.json()
            except Exception as exc:  # noqa: BLE001
                logger.warning("易支付 V1 下单失败：%s", exc)
                raise HTTPException(status_code=502, detail=f"支付网关无响应：{exc}") from exc

            if str(data.get("code")) != "1":
                msg = data.get("msg") or "未知错误"
                logger.warning("易支付 V1 下单被拒：%s", data)
                raise HTTPException(status_code=400, detail=f"支付网关拒绝下单：{msg}")

            trade_no = str(data.get("trade_no") or "")
            if data.get("qrcode"):
                return self._pack(order, channel, "qrcode", qr_text=str(data["qrcode"]), trade_no=trade_no)
            if data.get("payurl"):
                return self._pack(order, channel, "jump", pay_url=str(data["payurl"]), trade_no=trade_no)
            if data.get("urlscheme"):
                return self._pack(order, channel, "jump", pay_url=str(data["urlscheme"]), trade_no=trade_no)
            raise HTTPException(status_code=400, detail="支付网关没有返回可用的支付信息")

    @staticmethod
    def _pack(
        order: Order,
        channel: str,
        mode: str,
        *,
        qr_text: str = "",
        pay_url: str = "",
        trade_no: str = "",
    ) -> dict[str, Any]:
        return {
            "provider": "yipay",
            "channel": channel,
            "mode": mode,
            "qr_text": qr_text or None,
            "pay_url": pay_url or None,
            "trade_no": trade_no or None,
            "order_no": order.order_no,
            "amount": round(float(order.final_amount), 2),
            "message": "请扫码支付" if mode == "qrcode" else "已生成支付链接",
        }

    async def verify(self, params: dict, config: dict | None = None) -> dict[str, Any]:
        cfg = config or {}
        key = str(cfg.get("key") or "")
        platform_pub = str(cfg.get("platform_public_key") or "")
        if not key and not platform_pub:
            raise HTTPException(
                status_code=400,
                detail="易支付未配置：V1 需要商户密钥，V2 需要平台公钥，二者至少配一个",
            )

        sign_type = str(params.get("sign_type") or "").strip().upper()
        signature = str(params.get("sign") or "")
        md5_ok = bool(key) and yipay_verify(params, key)
        # RSA 签名是 base64，肯定比 32 位 MD5 长；按长度先粗筛，省一次公钥解析
        rsa_ok = (
            bool(platform_pub)
            and len(signature) > 64
            and yipay_rsa_verify(params, platform_pub)
        )

        if not (md5_ok or rsa_ok):
            logger.warning(
                "易支付回调验签失败（sign_type=%s）：%s",
                sign_type or "MD5",
                {k: v for k, v in params.items() if k != "sign"},
            )
            raise HTTPException(status_code=400, detail="签名校验失败")

        pid = str(cfg.get("pid") or "")
        if pid and str(params.get("pid") or "") not in ("", pid):
            raise HTTPException(status_code=400, detail="回调的商户号与本平台不一致")

        status = str(params.get("trade_status") or "").upper()
        if status not in ("TRADE_SUCCESS", "SUCCESS"):
            raise HTTPException(status_code=400, detail=f"交易未成功：{status or '空'}")

        order_no = str(params.get("out_trade_no") or "").strip()
        if not order_no:
            raise HTTPException(status_code=400, detail="回调缺少 out_trade_no")

        try:
            amount = float(params.get("money") or 0)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="回调金额格式不对")

        return {
            "order_no": order_no,
            "trade_no": str(params.get("trade_no") or ""),
            "amount": round(amount, 2),
            "channel": str(params.get("type") or ""),
        }


PROVIDERS: dict[str, PaymentProvider] = {
    ManualProvider.key: ManualProvider(),
    YipayProvider.key: YipayProvider(),
}


def get_provider(key: str | None) -> PaymentProvider:
    provider = PROVIDERS.get(key or "manual")
    if provider is None:
        raise HTTPException(status_code=400, detail=f"不支持的支付渠道：{key}")
    return provider


def list_providers(config: dict | None = None) -> list[dict[str, Any]]:
    """给前端列渠道。易支付只有在配好 pid/key 之后才值得显示。"""
    cfg = config or {}
    out: list[dict[str, Any]] = []
    for provider in PROVIDERS.values():
        item: dict[str, Any] = {
            "key": provider.key,
            "label": provider.label,
            "redirect": bool(provider.redirect),
        }
        if provider.key == YipayProvider.key:
            item["available"] = bool(cfg.get("pid") and cfg.get("key") and cfg.get("gateway"))
            item["channels"] = list(YIPAY_CHANNELS)
            item["channel"] = cfg.get("channel") or "alipay"
        out.append(item)
    return out
