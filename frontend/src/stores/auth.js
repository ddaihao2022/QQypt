import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { authApi } from '@/api/auth'

export const useAuthStore = defineStore('auth', () => {
  const token = ref(localStorage.getItem('token') || null)
  const user = ref(JSON.parse(localStorage.getItem('user') || 'null'))

  const isAuthenticated = computed(() => !!token.value)
  const isAdmin = computed(() => user.value?.role === 'admin')

  function persist(accessToken, userData) {
    token.value = accessToken
    user.value = userData
    localStorage.setItem('token', accessToken)
    localStorage.setItem('user', JSON.stringify(userData))
  }

  // captcha：极验通过后的四个字段；未启用极验时传 null
  async function login(username, password, captcha = null) {
    const res = await authApi.login({ username, password, captcha })
    const { access_token: accessToken, user: userData } = res.data
    persist(accessToken, userData)
    return userData
  }

  // payload: { username, password, email, email_code, captcha }
  async function register(payload) {
    await authApi.register(payload)
    return login(payload.username, payload.password)
  }

  // 进页面时刷新一次，避免后端改了角色 / 被禁用后前端还以为是登录态
  async function refresh() {
    if (!token.value) return null
    try {
      const res = await authApi.getMe()
      user.value = res.data
      localStorage.setItem('user', JSON.stringify(res.data))
      return res.data
    } catch (err) {
      logout()
      return null
    }
  }

  function logout() {
    token.value = null
    user.value = null
    localStorage.removeItem('token')
    localStorage.removeItem('user')
  }

  return {
    token,
    user,
    isAuthenticated,
    isAdmin,
    login,
    register,
    refresh,
    logout,
  }
})
