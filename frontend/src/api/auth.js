import api from './index'

export const authApi = {
  // 登录：后端 /login 收 JSON，/token 收 form（后者只给 Swagger 用）
  // captcha 是极验通过后的 {lot_number, captcha_output, pass_token, gen_time}
  login(data) {
    return api.post('/v1/auth/login', {
      username: data.username,
      password: data.password,
      captcha: data.captcha || null,
    })
  },

  register(data) {
    return api.post('/v1/auth/register', {
      username: data.username,
      password: data.password,
      email: data.email || null,
      email_code: data.email_code || null,
      // 代理邀请码（选填）：后端命中就绑定上级代理，无效码直接忽略、不报错
      invite_code: data.invite_code || null,
      captcha: data.captcha || null,
    })
  },

  // 登录页先问后端：要不要加载极验、注册是否强制验证邮箱
  securityConfig() {
    return api.get('/v1/auth/security-config')
  },

  // purpose: register / bind / reset
  sendEmailCode(data) {
    return api.post('/v1/auth/email-code', {
      email: data.email,
      purpose: data.purpose || 'register',
    })
  },

  // 已登录带 token；未登录可传 username + password 证明身份（老账号补绑邮箱）
  bindEmail(data) {
    return api.post('/v1/auth/bind-email', {
      email: data.email,
      code: data.code,
      username: data.username || null,
      password: data.password || null,
    })
  },

  // 找回密码：account 可以是用户名或邮箱
  forgotPassword(data) {
    return api.post('/v1/auth/forgot-password', data)
  },

  resetPassword(data) {
    return api.post('/v1/auth/reset-password', data)
  },

  getMe() {
    return api.get('/v1/auth/me')
  },

  updateMe(data) {
    return api.put('/v1/auth/me', null, { params: data })
  },
}
