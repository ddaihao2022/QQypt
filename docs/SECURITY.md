# 登录与账号安全

这份文档说明「现在这套登录是怎么把关的」，以及**为什么这么设计**。
改认证相关代码前先读一遍，别在别处再写一套并行逻辑。

## 一、登录链路（严格模式）

```
浏览器               后端                     极验                     邮箱
  │  用户名/密码  ──▶  │                        │                       │
  │  （已过极验）      │  ① 查失败次数（IP/账号）│                       │
  │                    │  ② 调 /validate 二次校验 ─▶│                      │
  │                    │  ③ 校验密码（bcrypt）   │                       │
  │                    │  ④ 封禁判断             │                       │
  │                    │  ⑤ 邮箱是否已验证       │                       │
  │  ◀── JWT（7 天）── │                        │                       │
```

判定顺序是刻意的：

1. **先锁再验**：失败次数超阈值直接 429，连密码都不校验 —— 让撞库付出时间成本；
2. **再验验证码**：极验服务端二次校验失败就拒绝，且**极验不可用时也拒绝**
   （不能因为打挂极验就绕过验证）；
3. **再验密码**：`bcrypt`（passlib），失败只回「用户名或密码错误」，不区分账号是否存在；
4. **封禁优先于登录成功**：`is_active=false` 的账号即使密码正确也不发 token；
5. **邮箱未验证**：返回 `403 {"code":"EMAIL_NOT_VERIFIED"}`，前端弹「补绑邮箱」。

## 二、极验（行为验证）

配置（`.env`）：

```
GEE_CAPTCHA_ID=a41747af3286fc5a94faf14d3df435a1
GEE_CAPTCHA_KEY=6b9d91e2d68838485de4ccfab0bab907
GEE_CAPTCHA_ENABLED=true
```

- **私钥只在服务端**：前端只拿到 `captcha_id`（`GET /auth/security-config`）。
- 二次校验：`POST https://gcaptcha4.geetest.com/validate?captcha_id=…`，
  参数含 `lot_number / captcha_output / pass_token / gen_time`，
  以及 `sign_token = HMAC-SHA256(lot_number, captcha_key)`；
  返回 `result == "success"` 才算通过。
- 覆盖范围：登录、注册、找回密码。**Swagger 的 `/auth/token` 在严格模式下直接关闭**。
- 本地开发：不配 id/key 时 `captcha_enabled=false`，前端不加载极验，后端直接放行。

前端实现见 `frontend/src/composables/useGeeTest.js`（脚本懒加载、8 秒超时、实例复用）。

## 三、邮箱验证码

配置：`SMTP_HOST=smtp.163.com`、`SMTP_PORT=465`、`SMTP_SSL=true`、
`SMTP_USER=daiyubot@163.com`、`SMTP_PASSWORD=授权码`（**不是邮箱登录密码**）。

| 规则 | 值 | 原因 |
|---|---|---|
| 长度 | 6 位数字 | 够用且好输入 |
| 存储 | `sha256(code + email + purpose)` | 库被拖走也拿不到码 |
| 有效期 | `EMAIL_CODE_TTL_MINUTES=10` | 常规 |
| 一次性 | 校验通过写 `consumed_at`；重新签发会作废旧码 | 防重放 |
| 试错上限 | `EMAIL_CODE_MAX_ATTEMPTS=5` | 6 位空间不能被暴力枚举 |
| 限频 | 同邮箱/同 IP 每小时 `EMAIL_CODE_HOURLY_LIMIT=10` 封，重发间隔 60 秒 | 防被当轰炸器 |
| 用途隔离 | `register` / `bind` / `reset` 分开校验 | 注册码不能拿去改密码 |

本地没有 SMTP 时，`DEBUG=true` 下会把验证码直接回给前端（`debug_code`），
所以本地跑回归不需要真发信；生产不会出现这个字段。

## 四、注册、绑定与找回

| 场景 | 要求 | 接口 |
|---|---|---|
| 注册 | 严格模式：邮箱必填 + 验证码校验通过 + 密码 ≥8 位且含字母数字 | `POST /auth/register` |
| 绑定/更换邮箱 | 邮箱验证码；身份可以是登录态，也可以是「用户名 + 密码」 | `POST /auth/bind-email` |
| 找回密码 | 极验；账号存在才发邮件；令牌只存 sha256、单次、30 分钟 | `POST /auth/forgot-password` |

**为什么允许「用户名 + 密码」绑定邮箱**：严格模式下未验证邮箱的账号登录会被 403 拦住，
如果绑定接口也要求登录，老账号就永远进不来（死锁）。密码已经能证明身份，
再用邮箱验证码证明「这个邮箱是他的」，就够了。

**为什么 `/auth/me` 不许直接改邮箱**：邮箱是找回密码的凭据。
如果拿到 token 就能改邮箱，攻击者改完再走找回密码就能永久接管账号，
所以这条路被堵死，只能走验证码。

## 五、管理员

```bash
# 在 backend 目录（会删 admin、建 daiyu）
python tools/create_admin.py --dry-run
python tools/create_admin.py
```

当前超级管理员：`daiyu`（角色 admin，邮箱 `daiyubot@163.com`，已验证）。
默认密码在工具里写死成这次的指定值，**上线后尽快改掉**（改密码走「找回密码」流程即可）。

`admin` 账号会被删除（连带清掉它的机器人、插件安装、流水）。

## 六、严格模式开关

```python
settings.strict_auth = AUTH_STRICT or not DEBUG
```

- 生产：`docker-compose.yml` 里 `DEBUG=false` + `AUTH_STRICT=true` → 全量校验；
- 本地：`DEBUG=true` → 宽松（不弹极验、注册不强制邮箱），否则每次调试都要收信；
- 想在本地复现生产行为：`.env.local` 里加 `AUTH_STRICT=true`，
  并配 `GEE_CAPTCHA_*`（或直接看 `tests/auth_security_test.py` 的断言）。

## 七、当前没做的（别误以为已有）

| 项 | 现状 | 建议 |
|---|---|---|
| MFA（TOTP/短信） | 没有 | 管理端账号值得加 TOTP |
| JWT 吊销 | 无黑名单，7 天自然过期 | 需要「立即踢下线」时加 `token_version` 字段 |
| 登录设备/IP 白名单 | 没有 | 管理端可加；普通用户不建议 |
| 密码历史与强制轮换 | 没有 | 合规场景才需要 |
| 极验降级策略 | 极验挂了就拒绝登录 | 可接受；若嫌太硬，可加「仅限已登录设备放行」 |
| 邮件被盗后重置 | 走标准找回流程 | 建议开启 163 的异地登录提醒 |

## 八、邮件模板

验证码、重置密码、交易通知都走 `app/services/mail_templates.py`，输出 **HTML + 纯文本双版本**
（`mailer.build_message()` 拼成 `multipart/alternative`）。

| 模板 | 内容 |
|---|---|
| `render_code_email` | 注册 / 绑定邮箱 / 重置密码的验证码；验证码逐字加空格，等宽大字距，方便读和复制 |
| `render_reset_email` | 重置链接；一个胶囊按钮 + 一行可复制的原始链接 |
| `render_paid_email` | **充值到账 / 支付成功**；大字金额 + 订单明细（订单号、支付方式、到账后余额、交付结果）+「查看钱包」 |

设计约束（不是审美问题，是兼容性）：

- **只用 table + 行内样式**：邮件客户端不支持 flex/grid，`<style>` 会被部分客户端剥掉，外链 CSS 一律不加载；
- **不用外链图片**：图标一律用色块/文字，避免「图片被拦」后整封信空白；
- **预标题** 用 `font-size:0` + 与底色同色，渲染器无视 `display:none` 时也看不见；
- **所有用户输入 `html.escape`**：邮箱、用户名、链接里的 `&` 都不会破版，也堵住 HTML 注入；
- **`Auto-Submitted: auto-generated`**：明确是系统通知，避免被当成营销邮件或触发自动回复。

预览（不发信、不需要 SMTP）：

```bash
cd backend
python tests/mail_template_test.py   # 27 项断言 + 输出 .build/mail-preview-{code,reset}.html
```

## 九、验证清单

```bash
cd backend
python tests/auth_security_test.py   # 30 项：配置下发、发码限频、错码/缺码、单次性、绑定、极验、风控
python tests/mail_template_test.py   # 27 项：模板文案、验证码、转义、MIME 结构（text+html）
python tests/order_mail_test.py      # 21 项：到账/支付成功通知（渲染、跳过规则、假 sender 截获）
python tests/password_test.py        # 找回密码全流程（令牌复用/过期/管理员兜底）
python tests/smoke_test.py           # 注册→绑定→回调→回复，确认主链路没被安全改造打断
```

生产上还想手工确认两件事：

1. `GET /api/v1/auth/security-config` 是否返回 `strict: true` 与 `captcha_enabled: true`；
2. 注册页是否能真的收到 163 发来的验证码（SMTP 授权码对了才有信）。
   也可以用 `.build/verify_mail_prod.py`：它会真发一封再用 IMAP 把 HTML 部分拉下来核对。
