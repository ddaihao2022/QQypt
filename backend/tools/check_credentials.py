"""凭据自检：直接打 QQ 的接口，确认 AppID / AppSecret 是否真的能用。

跳过平台、跳过浏览器、跳过截图，只验证这一件事：
**这对凭据在 api.bot.qq.com 上能不能换到 access_token。**

用法：

    # 交互式（密钥不回显、不落盘、不上命令行历史）
    python tools/check_credentials.py --appid 102795275

    # 直接给（会留在 shell 历史里，谨慎）
    python tools/check_credentials.py --appid 102795275 --secret XXXX

    # 顺便确认这个 AppID 是不是机器人应用
    python tools/check_credentials.py --appid 102795275 --get-me

判定依据来自官方 access-token 文档：
    100001 Too many requests        请求过频
    100007 appid invalid            AppID 无效，或机器人封禁/已删除
    100016 invalid appid or secret  appId 与 clientSecret 与开放平台不一致
    10004  机器人不存在

注意：这个接口失败时 HTTP 返回码仍然是 200，必须看响应体的 code。
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys

import httpx

TOKEN_URL = "https://api.bot.qq.com/app/getAppAccessToken"
ME_URL = "https://api.bot.qq.com/users/@me"

HINTS = {
    100001: "请求过于频繁，等一会儿再试",
    100007: "AppID 无效，或机器人被封禁/已删除。去开放平台确认机器人状态",
    100016: (
        "appId 与 clientSecret 不匹配。逐字核对开放平台「开发设置」里的值；\n"
        "            AppSecret 重置过的话旧值立即失效；\n"
        "            注意区分 AppID 与 Secret（AppID 是纯数字，Secret 是字母数字混合）"
    ),
    10004: "该 AppID 对应的机器人不存在，确认是不是「机器人」应用的 AppID",
}


def mask(secret: str) -> str:
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:4]}{'*' * (len(secret) - 8)}{secret[-4:]}"


def main() -> int:
    parser = argparse.ArgumentParser(description="QQ 机器人凭据自检")
    parser.add_argument("--appid", required=True, help="AppID")
    parser.add_argument("--secret", default="", help="AppSecret（留空则交互式输入，不回显）")
    parser.add_argument("--get-me", action="store_true", help="额外调 /users/@me 确认是机器人应用")
    args = parser.parse_args()

    appid = args.appid.strip()
    secret = args.secret.strip()
    if not secret:
        secret = getpass.getpass("粘贴 AppSecret（不回显）：").strip()

    print(f"AppID    : {appid}")
    print(f"AppSecret: {mask(secret)}  （{len(secret)} 个字符）")
    if len(secret) != 32:
        # 不用 emoji / 特殊符号：中文 Windows 控制台是 GBK，会直接抛 UnicodeEncodeError
        print(f"           [!] 常见长度是 32，你给的是 {len(secret)} -- 是否有字符抄漏/抄错？")
    print()

    with httpx.Client(timeout=25.0) as client:
        try:
            resp = client.post(
                TOKEN_URL,
                json={"appId": appid, "clientSecret": secret},
                headers={"Content-Type": "application/json"},
            )
        except httpx.HTTPError as exc:
            print(f"网络异常：{exc}")
            return 2

        try:
            body = resp.json() if resp.content else {}
        except ValueError:
            body = {"_raw": resp.text[:300]}

        token = body.get("access_token")
        if not token:
            code = body.get("code")
            message = body.get("message")
            print(f"[FAIL] 拿不到 token")
            print(f"   HTTP {resp.status_code}  code={code}  message={message}")
            hint = HINTS.get(code) if isinstance(code, int) else None
            if hint:
                print(f"   官方含义：{hint}")
            elif code is None:
                print(f"   响应体：{json.dumps(body, ensure_ascii=False)[:300]}")
            return 1

        expires = body.get("expires_in")
        print(f"[OK] 凭据有效，access_token = {token[:8]}...  有效期 {expires} 秒")

        if args.get_me:
            r = client.get(ME_URL, headers={"Authorization": f"QQBot {token}"})
            if r.status_code == 200:
                me = r.json()
                name = me.get("username") or me.get("nickname")
                print(f"   机器人：{name}  avatar={'有' if me.get('avatar') else '无'}")
                print(f"   原始返回：{json.dumps(me, ensure_ascii=False)[:300]}")
            else:
                print(f"   /users/@me 返回 HTTP {r.status_code}：{r.text[:200]}")
                print("   拿到 token 但取不到机器人资料，可能是应用类型不匹配（不是机器人应用）")

    return 0


if __name__ == "__main__":
    sys.exit(main())
