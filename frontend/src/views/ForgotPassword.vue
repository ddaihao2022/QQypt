<template>
  <div class="auth">
    <div class="auth-glow auth-glow--blue" />
    <div class="auth-glow auth-glow--pink" />

    <main class="auth-card">
      <div class="mark"><KeyOutlined /></div>
      <h1 class="title">找回密码</h1>
      <p class="subtitle">输入用户名或邮箱，我们给你一条重置链接</p>

      <!-- 1) 输入账号 -->
      <a-form
        v-if="phase === 'account'"
        :model="accountForm"
        layout="vertical"
        class="form"
        @finish="handleForgot"
      >
        <a-form-item
          name="account"
          :rules="[{ required: true, message: '请输入用户名或邮箱' }]"
        >
          <a-input
            v-model:value="accountForm.account"
            size="large"
            placeholder="用户名或邮箱"
            autocomplete="username"
          >
            <template #prefix><UserOutlined class="field-icon" /></template>
          </a-input>
        </a-form-item>

        <a-button
          type="primary"
          html-type="submit"
          size="large"
          block
          :loading="loading"
          class="submit"
        >
          发送重置链接
        </a-button>
      </a-form>

      <!-- 2) 本地自测：直接把令牌给出来，就地改密 -->
      <template v-else-if="phase === 'token'">
        <div class="notice notice--soft">
          <p class="notice-text">{{ notice }}</p>
          <p class="notice-text notice-text--muted">
            当前环境没有配置发信服务，重置令牌直接给你：
          </p>
          <code class="token-box">{{ resetToken }}</code>
        </div>

        <a-form
          :model="tokenForm"
          layout="vertical"
          class="form"
          @finish="handleReset"
        >
          <a-form-item
            name="password"
            :rules="[
              { required: true, message: '请输入新密码' },
              { min: 6, message: '至少 6 个字符' },
            ]"
          >
            <a-input-password
              v-model:value="tokenForm.password"
              size="large"
              placeholder="新密码"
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
              v-model:value="tokenForm.confirm"
              size="large"
              placeholder="确认新密码"
              autocomplete="new-password"
            >
              <template #prefix><LockOutlined class="field-icon" /></template>
            </a-input-password>
          </a-form-item>

          <a-button
            type="primary"
            html-type="submit"
            size="large"
            block
            :loading="loading"
            class="submit"
          >
            设置新密码
          </a-button>
        </a-form>

        <a-button type="link" size="small" class="ghost" @click="restart">
          换一个账号
        </a-button>
      </template>

      <!-- 3) 已发邮件 -->
      <template v-else-if="phase === 'sent'">
        <div class="notice">
          <MailOutlined class="notice-icon" />
          <p class="notice-text">{{ notice }}</p>
          <p class="notice-text notice-text--muted">
            链接 30 分钟内有效，只能用一次。没收到的话看看垃圾邮件，或联系管理员。
          </p>
        </div>

        <a-button size="large" block class="submit" @click="restart">
          再用别的账号试一次
        </a-button>
      </template>

      <!-- 4) 改密成功 -->
      <template v-else>
        <div class="notice notice--ok">
          <CheckCircleOutlined class="notice-icon notice-icon--ok" />
          <p class="notice-text">{{ notice }}</p>
        </div>

        <RouterLink to="/login">
          <a-button type="primary" size="large" block class="submit">去登录</a-button>
        </RouterLink>
      </template>

      <p class="footnote">
        <RouterLink to="/login" class="back">
          <ArrowLeftOutlined /> 返回登录
        </RouterLink>
      </p>
    </main>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import {
  ArrowLeftOutlined,
  CheckCircleOutlined,
  KeyOutlined,
  LockOutlined,
  MailOutlined,
  UserOutlined,
} from '@ant-design/icons-vue'
import { useRoute } from 'vue-router'
import { authApi } from '@/api/auth'
import { detailText } from '@/api/index'
import { useGeeTest } from '@/composables/useGeeTest'

const route = useRoute()

// 后端安全策略：配了极验就要先过行为验证
const security = ref({ captcha_enabled: false, captcha_id: '' })
const gee = useGeeTest(() => (security.value.captcha_enabled ? security.value.captcha_id : ''))

// account: 输入账号 / token: 本地拿到令牌就地改密 / sent: 已发邮件 / done: 改密成功
const phase = ref('account')
const loading = ref(false)
const notice = ref('如果该账号存在，我们已发送重置链接')
const resetToken = ref('')

const accountForm = ref({ account: '' })
const tokenForm = ref({ password: '', confirm: '' })

const matchPassword = (_rule, value) => {
  if (value !== tokenForm.value.password) return Promise.reject('两次输入不一致')
  return Promise.resolve()
}

const useToken = (token) => {
  resetToken.value = String(token)
  phase.value = 'token'
}

const restart = () => {
  tokenForm.value = { password: '', confirm: '' }
  resetToken.value = ''
  phase.value = 'account'
}

const handleForgot = async () => {
  loading.value = true
  try {
    let captcha = null
    try {
      captcha = await gee.verify()
    } catch (err) {
      message.warning(err?.message || '请先完成验证')
      return
    }
    const { data } = await authApi.forgotPassword({
      account: accountForm.value.account.trim(),
      captcha,
    })
    notice.value = data?.message || '如果该账号存在，我们已发送重置链接'
    // 后端没配 SMTP 且 debug 时会把令牌回给前端，本地可以不走邮件
    if (data?.reset_token) useToken(data.reset_token)
    else phase.value = 'sent'
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    if (text) message.error(text)
    else if (!error?.response) message.error('网络异常，请检查后端是否在运行')
  } finally {
    loading.value = false
  }
}

const handleReset = async () => {
  loading.value = true
  try {
    const { data } = await authApi.resetPassword({
      token: resetToken.value,
      new_password: tokenForm.value.password,
    })
    notice.value = data?.message || '密码已重置，请用新密码登录'
    phase.value = 'done'
  } catch (error) {
    if (!error?.response) message.error('网络异常，请检查后端是否在运行')
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  const token = route.query.reset_token
  if (typeof token === 'string' && token) {
    notice.value = '重置链接已识别，设置一个新密码就能登录'
    useToken(token)
  }
  try {
    const { data } = await authApi.securityConfig()
    if (data) security.value = { ...security.value, ...data }
    if (security.value.captcha_enabled) gee.init()
  } catch (error) {
    // 拿不到策略就按「不需要验证码」走
  }
})
</script>

<style scoped>
.auth {
  position: relative;
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  /* 与登录页同一套品牌底：蓝 + 荧光绿的极浅光斑 */
  background:
    radial-gradient(620px 360px at 10% -10%, rgba(20, 107, 255, 0.14), transparent 70%),
    radial-gradient(560px 340px at 100% 110%, rgba(201, 255, 61, 0.32), transparent 70%),
    var(--brand-bg);
  overflow: hidden;
}

/* 和 Login 一致的两团柔光 */
.auth-glow {
  position: absolute;
  width: 620px;
  height: 620px;
  border-radius: 50%;
  filter: blur(120px);
  opacity: 0.35;
  pointer-events: none;
}

.auth-glow--blue {
  background: #bfd8ff;
  top: -240px;
  left: -180px;
}

.auth-glow--pink {
  background: var(--brand-lime);
  bottom: -260px;
  right: -200px;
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

.mark {
  width: 46px;
  height: 46px;
  margin: 0 auto 18px;
  border-radius: 14px;
  background: var(--brand-blue);
  color: #fff;
  font-size: 20px;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 10px 24px rgba(20, 107, 255, 0.24);
}

.title {
  font-size: 24px;
  font-weight: 900;
  letter-spacing: -0.04em;
  margin-bottom: 6px;
}

.subtitle {
  color: var(--apple-text-secondary);
  font-size: 13.5px;
  margin-bottom: 24px;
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

.notice {
  margin-bottom: 18px;
  padding: 18px 16px;
  border-radius: 14px;
  background: var(--apple-surface-muted, #fbfbfd);
  text-align: left;
}

.notice--soft {
  background: #eef4ff;
}

.notice--ok {
  background: #eaf9ee;
  text-align: center;
}

.notice-icon {
  display: block;
  margin: 0 auto 8px;
  font-size: 22px;
  color: var(--apple-blue);
}

.notice-icon--ok {
  color: #1f9d47;
}

.notice-text {
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--apple-text, #1d1d1f);
  margin: 0;
}

.notice-text--muted {
  margin-top: 6px;
  color: var(--apple-text-secondary);
  font-size: 12.5px;
}

.token-box {
  display: block;
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid var(--apple-border, #e8e8ed);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1.6;
  color: var(--apple-text, #1d1d1f);
  word-break: break-all;
  user-select: all;
}

.ghost {
  margin-top: 10px;
  color: var(--apple-text-secondary);
}

.footnote {
  margin-top: 20px;
  font-size: 12px;
  color: var(--apple-text-tertiary);
  line-height: 1.7;
}

.back {
  color: var(--apple-blue);
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

@media (max-width: 420px) {
  .auth-card {
    padding: 32px 22px 24px;
  }
}
</style>
