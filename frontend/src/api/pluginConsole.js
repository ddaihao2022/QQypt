import api from './index'

// 插件控制台：看插件运行日志、手动触发、重启
export const pluginConsoleApi = {
  logs(installId, limit = 200) {
    return api.get(`/v1/plugin-console/${installId}/logs`, { params: { limit } })
  },
  clear(installId) {
    return api.delete(`/v1/plugin-console/${installId}/logs`)
  },
  restart(installId) {
    return api.post(`/v1/plugin-console/${installId}/restart`)
  },
  test(installId) {
    return api.post(`/v1/plugin-console/${installId}/test`)
  },

  /**
   * 打开 SSE 实时流。
   * EventSource 不能带自定义 header，所以 token 走查询参数（后端专门支持了）。
   * 返回 EventSource 实例，调用方负责 close()。
   */
  openStream(installId, onMessage, onError) {
    const token = localStorage.getItem('token') || ''
    const url = `/api/v1/plugin-console/${installId}/stream?token=${encodeURIComponent(token)}`
    const es = new EventSource(url)
    es.onmessage = (event) => {
      try {
        onMessage(JSON.parse(event.data))
      } catch (e) {
        /* 忽略非 JSON 行（心跳注释不会走到这里） */
      }
    }
    if (onError) es.onerror = onError
    return es
  },
}
