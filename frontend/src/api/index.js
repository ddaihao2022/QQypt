import axios from 'axios'
import { message } from 'ant-design-vue'
import { useAuthStore } from '@/stores/auth'

const api = axios.create({
  baseURL: '/api',
  timeout: 30000,
})

// 登录相关接口自己给错误提示（要区分「密码错」「邮箱没验证」「需要验证码」），
// 不交给全局兜底，否则只会弹一句没用的「登录已过期」。
const AUTH_FLOW =
  /\/v1\/auth\/(login|register|email-code|forgot-password|reset-password|bind-email|security-config)/

// 请求拦截器
api.interceptors.request.use(
  (config) => {
    const authStore = useAuthStore()
    if (authStore.token) {
      config.headers.Authorization = `Bearer ${authStore.token}`
    }
    return config
  },
  (error) => {
    return Promise.reject(error)
  }
)

// 后端的 detail 可能是字符串，也可能是 {code, message}（机器可读 + 人话）
export const detailText = (detail) => {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (typeof detail.message === 'string') return detail.message
  if (typeof detail.msg === 'string') return detail.msg
  return ''
}

export const detailCode = (detail) => {
  if (detail && typeof detail === 'object' && typeof detail.code === 'string') {
    return detail.code
  }
  return ''
}

// 响应拦截器
api.interceptors.response.use(
  (response) => {
    return response
  },
  (error) => {
    const url = error.config?.url || ''
    const fromAuthFlow = AUTH_FLOW.test(url)

    // 页面声明了 silent 的可选请求（例如后端还没上线的端点）：不弹全局提示，
    // 让页面自己降级（显示 0 / 不渲染），避免"页面明明能用却先弹一句请求失败"。
    if (error.config?.silent) {
      return Promise.reject(error)
    }

    if (error.response) {
      const { status, data } = error.response
      const text = detailText(data?.detail)

      // 登录/注册这些流程的错误由页面自己呈现
      if (fromAuthFlow) {
        return Promise.reject(error)
      }

      if (status === 401) {
        message.error('登录已过期，请重新登录')
        const authStore = useAuthStore()
        authStore.logout()
        window.location.href = '/login'
      } else if (status === 403) {
        message.error(text || '无权限访问')
      } else if (status >= 500) {
        message.error('服务器错误，请稍后重试')
      } else if (text) {
        message.error(text)
      } else {
        message.error('请求失败')
      }
    } else if (!fromAuthFlow) {
      message.error('网络错误，请检查连接')
    }

    return Promise.reject(error)
  }
)

export default api
