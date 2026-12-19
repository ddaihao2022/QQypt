<template>
  <div class="auth">
    <!-- 左：品牌面板（窄屏隐藏，改由卡片内的标志承担） -->
    <section class="auth-visual" aria-label="QBot 介绍">
      <div class="visual-grid brand-grid" />
      <div class="visual-glow" />
      <div class="visual-top">
        <BrandMark :size="40" />
        <span class="visual-wordmark">QBot</span>
        <span class="visual-tag">机器人开放平台</span>
      </div>
      <div class="visual-copy">
        <h1 class="visual-title">连接好<span class="accent">机器人</span><br />发现新玩法</h1>
        <p class="visual-sub">一个可信、开放、有活力的 QQ 官方机器人分发平台。</p>
        <ul class="visual-points">
          <li>凭据加密代持，AppSecret 永不出库</li>
          <li>Webhook / WebSocket 双通道，绑定时就选好</li>
          <li>插件、快捷回复、自定义 API 一套配齐</li>
        </ul>
      </div>
      <p class="visual-foot">官方安全认证 · VERIFIED</p>
    </section>

    <!-- 右：登录 / 注册表单 -->
    <main class="auth-panel">
      <div class="auth-card">
        <BrandMark class="card-mark" :size="44" />
        <h2 class="title">QQ 机器人平台</h2>
        <p class="subtitle">托管你的官方机器人，配置回复、插件与 API</p>

      <a-segmented
        v-model:value="mode"
        :options="modeOptions"
        block
        class="mode-switch"
      />

      <a-alert
        v-if="captchaDegraded"
        type="warning"
        show-icon
        class="captcha-note"
        message="人机验证暂时加载失败"
        description="本次已改用邮箱验证码校验，注册与找回密码都仍需要邮箱验证码。"
      />

      <a-form
        v-if="mode === 'login'"
        :model="loginForm"
        layout="vertical"
        class="form"
        @finish="handleLogin"
      >
        <a-form-item name="username" :rules="[{ required: true, message: '请输入用户名' }]">
          <a-input
            v-model:value="loginForm.username"
            size="large"
            placeholder="用户名"
            autocomplete="username"
          >
            <template #prefix><UserOutlined class="field-icon" /></template>
          </a-input>
        </a-form-item>

        <a-form-item name="password" :rules="[{ required: true, message: '请输入密码' }]">
          <a-input-password
            v-model:value="loginForm.password"
            size="large"
            placeholder="密码"
            autocomplete="current-password"
          >
            <template #prefix><LockOutlined class="field-icon" /></template>
          </a-input-password>
        </a-form-item>

        <div class="forgot-row">
          <RouterLink to="/forgot-password" class="forgot-link">忘记密码？</RouterLink>
        </div>

        <a-button
          type="primary"
          html-type="submit"
          size="large"
          block
          :loading="loading"
          class="submit"
        >
          登录
        </a-button>
      </a-form>

      <a-form
        v-else
        :model="registerForm"
        layout="vertical"
        class="form"
        @finish="handleRegister"
      >
        <a-form-item
          name="username"
          :rules="[
            { required: true, message: '请输入用户名' },
            { min: 3, message: '至少 3 个字符' },
          ]"
        >
          <a-input
            v-model:value="registerForm.username"
            size="large"
            placeholder="用户名"
            autocomplete="username"
          >
            <template #prefix><UserOutlined class="field-icon" /></template>
          </a-input>
        </a-form-item>

        <a-form-item
          name="email"
          :rules="[
            { required: security.require_email_verification, message: '请填写邮箱' },
            { type: 'email', message: '邮箱格式不正确' },
          ]"
        >
          <a-input
            v-model:value="registerForm.email"
            size="large"
            placeholder="邮箱（用于找回密码与安全验证）"
            autocomplete="email"
          >
            <template #prefix><MailOutlined class="field-icon" /></template>
          </a-input>
        </a-form-item>

        <a-form-item
          v-if="security.require_email_verification"
          name="email_code"
          :rules="[{ required: true, message: '请填写邮箱验证码' }]"
        >
          <div class="code-row">
            <a-input
              v-model:value="registerForm.email_code"
              size="large"
              placeholder="6 位邮箱验证码"
              :maxlength="6"
              autocomplete="one-time-code"
            />
            <a-button
              size="large"
              :loading="sendingCode"
              :disabled="cooldown > 0"
              @click.prevent="sendCode('register')"
            >
              {{ cooldown > 0 ? `${cooldown}s` : '获取验证码' }}
            </a-button>
          </div>
        </a-form-item>

        <a-form-item
          name="password"
          :rules="[
            { required: true, message: '请输入密码' },
            { min: 6, message: '至少 6 个字符' },
          ]"
        >
          <a-input-password
            v-model:value="registerForm.password"
            size="large"
            placeholder="密码"
            autocomplete="new-password"
          >
            <template #prefix><LockOutlined class="field-icon" /></template>
          </a-input-password>
        </a-form-item>

        <a-form-item
          name="confirm"
          :rules="[{ required: true, message: '请再输入一次' }, { validator: matchPassword }]"
        >
          <a-input-password
            v-model:value="registerForm.confirm"
            size="large"
            placeholder="确认密码"
            autocomplete="new-password"
          >
            <template #prefix><LockOutlined class="field-icon" /></template>
          </a-input-password>
        </a-form-item>

        <!-- 邀请码（选填）：从代理邀请链接 ?invite=CODE 进来会自动填好 -->
        <a-form-item name="invite_code">
          <a-input
            v-model:value="registerForm.invite_code"
            size="large"
            placeholder="邀请码（选填）"
            :maxlength="16"
            autocomplete="off"
          >
            <template #prefix><GiftOutlined class="field-icon" /></template>
          </a-input>
        </a-form-item>
        <p class="invite-hint">
          {{ inviteFilled ? '已从邀请链接自动填入邀请码' : '有代理邀请码就填上，没有可以留空' }}
        </p>

        <a-button
          type="primary"
          html-type="submit"
          size="large"
          block
          :loading="loading"
          class="submit"
        >
          创建账号
        </a-button>
      </a-form>

      <p class="footnote">
        机器人的 AppID / AppSecret 在
        <a href="https://q.qq.com/qqbot" target="_blank" rel="noreferrer">QQ 开放平台</a>
        获取 · <a href="/help/" target="_blank" rel="noreferrer">使用手册</a>
      </p>
      </div>
    </main>

    <!-- 老账号没验证邮箱时：登录会被拦下，这里用「密码 + 邮箱验证码」补绑 -->
    <a-modal
      v-model:open="bindOpen"
      title="先验证邮箱"
      :footer="null"
      :mask-closable="false"
      :width="420"
      destroy-on-close
    >
      <a-alert
        type="warning"
        show-icon
        class="bind-alert"
        message="账号还没有验证邮箱"
        description="为了账号安全，必须绑定并验证邮箱后才能登录。验证码会发到你填写的邮箱。"
      />
      <a-form layout="vertical" class="bind-form" @finish="handleBind">
        <a-form-item label="邮箱" :rules="[{ required: true, message: '请填写邮箱' }, { type: 'email', message: '邮箱格式不正确' }]" name="bindEmail">
          <a-input v-model:value="bindForm.email" size="large" placeholder="you@example.com" />
        </a-form-item>
        <a-form-item label="邮箱验证码" name="bindCode" :rules="[{ required: true, message: '请填写验证码' }]">
          <div class="code-row">
            <a-input v-model:value="bindForm.code" size="large" :maxlength="6" placeholder="6 位验证码" />
            <a-button size="large" :loading="sendingCode" :disabled="cooldown > 0" @click.prevent="sendCode('bind', bindForm.email)">
              {{ cooldown > 0 ? `${cooldown}s` : '获取验证码' }}
            </a-button>
          </div>
        </a-form-item>
        <a-button type="primary" html-type="submit" size="large" block :loading="binding">
          验证并绑定
        </a-button>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import { GiftOutlined, LockOutlined, MailOutlined, UserOutlined } from '@ant-design/icons-vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { authApi } from '@/api/auth'
import { detailCode, detailText } from '@/api/index'
import BrandMark from '@/components/BrandMark.vue'
import { useGeeTest } from '@/composables/useGeeTest'

const router = useRouter()
const route = useRoute()
const authStore = useAuthStore()

const mode = ref('login')
const loading = ref(false)

// 后端下发的安全策略：要不要极验、注册是否强制验证邮箱
const security = ref({
  captcha_enabled: false,
  captcha_id: "",
  captcha_fallback: false,
  strict: false,
  require_email_verification: false,
  email_ttl_minutes: 10,
  email_resend_seconds: 60,
})

const gee = useGeeTest(() => (security.value.captcha_enabled ? security.value.captcha_id : ''))

const sendingCode = ref(false)
const cooldown = ref(0)
let cooldownTimer = null

const modeOptions = [
  { label: '登录', value: 'login' },
  { label: '注册', value: 'register' },
]

const loginForm = ref({ username: '', password: '' })
const registerForm = ref({
  username: '',
  email: '',
  email_code: '',
  password: '',
  confirm: '',
  // 代理邀请码（选填）：无效码后端会直接忽略，前端不做校验
  invite_code: '',
})
// 邀请链接进来的：只用来换一句提示文案，不影响提交
const inviteFilled = ref(false)

// 补绑邮箱（老账号没有 email_verified 时登录会被拦下）
const bindOpen = ref(false)
const binding = ref(false)
const bindForm = ref({ email: '', code: '' })
const bindIdentity = ref({ username: '', password: '' })

const matchPassword = (_rule, value) => {
  if (value !== registerForm.value.password) return Promise.reject('两次输入不一致')
  return Promise.resolve()
}

// 邀请码清洗：后端是 8 位大写字母数字、注册 schema 上限 16 位；
// 匹配时不区分大小写（后端会 upper），这里顺手统一成大写并截断
const pickInviteCode = (raw) => {
  const value = Array.isArray(raw) ? raw[0] : raw
  const code = String(value || '').trim().toUpperCase().slice(0, 16)
  return /^[A-Z0-9]+$/.test(code) ? code : ''
}

// 邀请链接 ?invite=CODE 自动填进「邀请码（选填）」；老链接可能被包在 redirect 里
const applyInviteFromQuery = () => {
  const query = route?.query || {}
  let code = pickInviteCode(query.invite)
  if (!code && typeof query.redirect === 'string') {
    const hit = query.redirect.match(/[?&]invite=([^&#]+)/)
    if (hit) {
      try {
        code = pickInviteCode(decodeURIComponent(hit[1]))
      } catch (e) {
        code = ''
      }
    }
  }
  if (!code) return
  registerForm.value.invite_code = code
  inviteFilled.value = true
  // 带邀请码进来基本就是要注册：直接把表单切到注册，省一次点击
  mode.value = 'register'
}

const afterAuth = () => {
  const target = route.query.redirect || '/bots'
  router.push(String(target))
}

const startCooldown = (seconds) => {
  cooldown.value = Math.max(1, Number(seconds) || 60)
  if (cooldownTimer) clearInterval(cooldownTimer)
  cooldownTimer = setInterval(() => {
    cooldown.value -= 1
    if (cooldown.value <= 0) {
      clearInterval(cooldownTimer)
      cooldownTimer = null
    }
  }, 1000)
}

const sendCode = async (purpose, emailOverride) => {
  const email = (emailOverride ?? registerForm.value.email ?? '').trim()
  if (!email) {
    message.warning('请先填写邮箱')
    return
  }
  sendingCode.value = true
  try {
    const { data } = await authApi.sendEmailCode({ email, purpose })
    message.success(data?.message || '验证码已发送')
    // 本地开发没配 SMTP 时后端会把码回传，直接填进去省事
    if (data?.debug_code) {
      if (purpose === 'bind') bindForm.value.code = data.debug_code
      else registerForm.value.email_code = data.debug_code
      message.info(`开发模式验证码：${data.debug_code}`)
    }
    startCooldown(security.value.email_resend_seconds || 60)
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    if (text) message.error(text)
    else if (!error?.response) message.error('网络异常，请检查后端是否在运行')
  } finally {
    sendingCode.value = false
  }
}


// 人机验证：极验脚本加载不出来（公网域名没进白名单最常见）时，
// 如果后台允许降级，就用「邮箱验证码 + 发码频率限制」兜底，别把用户卡死在注册页。
const captchaDegraded = ref(false)

const ensureCaptcha = async () => {
  if (!security.value.captcha_enabled) return null
  if (!security.value.captcha_id) {
    if (security.value.captcha_fallback) {
      captchaDegraded.value = true
      return { fallback: true }
    }
    throw new Error('人机验证未配置，请联系管理员')
  }
  try {
    const data = await gee.verify()
    captchaDegraded.value = false
    return data
  } catch (err) {
    if (security.value.captcha_fallback) {
      captchaDegraded.value = true
      message.warning('人机验证加载失败，本次改用邮箱验证码校验')
      return { fallback: true }
    }
    throw err
  }
}
const handleLogin = async () => {
  loading.value = true
  try {
    let captcha = null
    try {
      captcha = await ensureCaptcha()
    } catch (err) {
      message.warning(err?.message || '请先完成验证')
      return
    }
    await authStore.login(loginForm.value.username, loginForm.value.password, captcha)
    message.success('已登录')
    afterAuth()
  } catch (error) {
    const detail = error?.response?.data?.detail
    const code = detailCode(detail)
    if (code === 'EMAIL_NOT_VERIFIED') {
      // 让用户就地补绑邮箱，不用重新想怎么进系统
      bindIdentity.value = {
        username: loginForm.value.username,
        password: loginForm.value.password,
      }
      bindForm.value = { email: '', code: '' }
      bindOpen.value = true
      return
    }
    const text = detailText(detail)
    if (text) message.error(text)
    else if (!error?.response) message.error('网络异常，请检查后端是否在运行')
  } finally {
    loading.value = false
  }
}

const handleRegister = async () => {
  loading.value = true
  try {
    let captcha = null
    try {
      captcha = await ensureCaptcha()
    } catch (err) {
      message.warning(err?.message || '请先完成验证')
      return
    }
    await authStore.register({
      username: registerForm.value.username,
      password: registerForm.value.password,
      email: registerForm.value.email.trim(),
      email_code: registerForm.value.email_code.trim(),
      invite_code: registerForm.value.invite_code.trim() || null,
      captcha,
    })
    message.success('账号已创建')
    afterAuth()
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    if (text) message.error(text)
    else if (!error?.response) message.error('网络异常，请检查后端是否在运行')
  } finally {
    loading.value = false
  }
}

const handleBind = async () => {
  binding.value = true
  try {
    await authApi.bindEmail({
      email: bindForm.value.email.trim(),
      code: bindForm.value.code.trim(),
      username: bindIdentity.value.username,
      password: bindIdentity.value.password,
    })
    message.success('邮箱已验证，正在登录…')
    bindOpen.value = false
    await handleLogin()
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '绑定失败，请检查验证码')
  } finally {
    binding.value = false
  }
}

onMounted(async () => {
  // 邀请链接优先：先填好邀请码（并切到注册），再去问后端的安全策略
  applyInviteFromQuery()
  try {
    const { data } = await authApi.securityConfig()
    if (data) security.value = { ...security.value, ...data }
    // 配了极验就提前把脚本拉下来，别等用户点了登录才加载
    if (security.value.captcha_enabled) gee.init()
  } catch (error) {
    // 拿不到策略就按「不需要验证码」走，别把登录页卡死
  }
})

onBeforeUnmount(() => {
  if (cooldownTimer) clearInterval(cooldownTimer)
})
</script>

<style scoped>
.captcha-note {
  margin-bottom: 14px;
  border-radius: 12px;
}
.auth {
  position: relative;
  min-height: 100vh;
  display: grid;
  grid-template-columns: minmax(0, 1.02fr) minmax(420px, 0.98fr);
  background: var(--brand-bg);
}

/* ---------------- 左侧品牌面板（深色 ink，品牌规范里的「深色区块」） ---------------- */
.auth-visual {
  position: relative;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 40px;
  padding: 56px 64px;
  background: var(--brand-ink);
  color: #fff;
}

.visual-grid {
  position: absolute;
  inset: 0;
  opacity: 0.35;
  background-image:
    linear-gradient(rgba(255, 255, 255, 0.08) 1px, transparent 1px),
    linear-gradient(90deg, rgba(255, 255, 255, 0.08) 1px, transparent 1px);
  background-size: 56px 56px;
  mask-image: linear-gradient(to bottom, black, transparent 88%);
  -webkit-mask-image: linear-gradient(to bottom, black, transparent 88%);
  pointer-events: none;
}

.visual-glow {
  position: absolute;
  right: -140px;
  top: -120px;
  width: 460px;
  height: 460px;
  border-radius: 50%;
  background: rgba(201, 255, 61, 0.22);
  filter: blur(90px);
  pointer-events: none;
}

.visual-top {
  position: relative;
  display: flex;
  align-items: center;
  gap: 12px;
}

.visual-wordmark {
  font-size: 20px;
  font-weight: 900;
  letter-spacing: -0.05em;
}

.visual-tag {
  margin-left: 4px;
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid rgba(255, 255, 255, 0.18);
  color: rgba(255, 255, 255, 0.72);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.visual-copy {
  position: relative;
  max-width: 560px;
}

.visual-title {
  font-size: clamp(2.6rem, 4.4vw, 4.1rem);
  font-weight: 900;
  line-height: 0.95;
  letter-spacing: -0.06em;
  color: #fff;
  margin: 0;
}

.visual-title .accent {
  color: var(--brand-lime);
}

.visual-sub {
  margin-top: 22px;
  font-size: 15px;
  line-height: 1.7;
  color: rgba(255, 255, 255, 0.66);
  max-width: 420px;
}

.visual-points {
  margin-top: 28px;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 10px;
}

.visual-points li {
  position: relative;
  padding-left: 26px;
  font-size: 13.5px;
  color: rgba(255, 255, 255, 0.8);
}

.visual-points li::before {
  content: '';
  position: absolute;
  left: 0;
  top: 7px;
  width: 12px;
  height: 8px;
  border-left: 2px solid var(--brand-lime);
  border-bottom: 2px solid var(--brand-lime);
  transform: rotate(-45deg);
  border-radius: 1px;
}

.visual-foot {
  position: relative;
  font-size: 11.5px;
  font-weight: 700;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: rgba(255, 255, 255, 0.4);
}

/* ---------------- 右侧表单 ---------------- */
.auth-panel {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 40px 28px;
}

.auth-card {
  position: relative;
  width: 100%;
  max-width: 420px;
  background: var(--brand-surface);
  border: 1px solid var(--brand-border-soft);
  border-radius: 28px;
  padding: 38px 34px 28px;
  box-shadow: 0 2px 8px rgba(17, 24, 39, 0.04), 0 28px 64px rgba(17, 24, 39, 0.08);
  text-align: center;
}

/* 桌面端标志已经在左侧面板，卡片里只在窄屏显示 */
.card-mark {
  display: none;
  margin: 0 auto 16px;
}

.title {
  font-size: 24px;
  font-weight: 900;
  letter-spacing: -0.04em;
  margin-bottom: 6px;
}

.subtitle {
  color: var(--brand-text-secondary);
  font-size: 13.5px;
  margin-bottom: 24px;
}

.mode-switch {
  margin-bottom: 22px;
}

.form {
  text-align: left;
}

.field-icon {
  color: var(--apple-text-tertiary);
}

.form :deep(.ant-input-affix-wrapper-lg) {
  border-radius: 12px;
  padding-block: 10px;
}

.submit {
  height: 46px;
  font-size: 15px;
  margin-top: 4px;
}

.forgot-row {
  text-align: right;
  margin: -12px 0 16px;
}

.forgot-link {
  font-size: 12.5px;
  color: var(--apple-blue);
}

.footnote {
  margin-top: 20px;
  font-size: 12px;
  color: var(--apple-text-tertiary);
  line-height: 1.7;
}

.footnote a {
  color: var(--brand-blue);
}

/* 邀请码：选填项，提示行比普通表单项更轻，不抢主流程的注意力 */
.invite-hint {
  margin: -14px 0 16px;
  font-size: 12px;
  color: var(--brand-text-tertiary);
  line-height: 1.6;
}

/* 邮箱验证码：输入框 + 按钮同一行，按钮不换行 */
.code-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
}

.bind-alert {
  margin-bottom: 16px;
}

.bind-form {
  margin-top: 4px;
}

/* 窄屏：收起品牌面板，标志回到卡片顶部 */
@media (max-width: 900px) {
  .auth {
    grid-template-columns: 1fr;
    background:
      radial-gradient(600px 320px at 8% -10%, rgba(20, 107, 255, 0.12), transparent 70%),
      radial-gradient(520px 300px at 100% 110%, rgba(201, 255, 61, 0.28), transparent 70%),
      var(--brand-bg);
  }

  .auth-visual {
    display: none;
  }

  .auth-panel {
    padding: 32px 18px;
  }

  .card-mark {
    display: block;
  }
}

@media (max-width: 420px) {
  .auth-card {
    padding: 30px 22px 22px;
    border-radius: 24px;
  }

  .title {
    font-size: 21px;
  }
}
</style>
