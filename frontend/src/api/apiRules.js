import api from './index'

// 自定义 API 规则：指令/事件/定时触发 → 发一条 HTTP 请求 → 按模板回复
export const apiRulesApi = {
  // { total, items }
  list(botId) {
    return api.get('/v1/api-rules', { params: { bot_id: botId } })
  },

  create(data) {
    return api.post('/v1/api-rules', data)
  },

  // 局部更新：只传要改的字段
  update(id, data) {
    return api.patch(`/v1/api-rules/${id}`, data)
  },

  remove(id) {
    return api.delete(`/v1/api-rules/${id}`)
  },

  // 复制一条规则（副本默认停用由后端决定）
  clone(id) {
    return api.post(`/v1/api-rules/${id}/clone`)
  },

  // 试跑：真的发 HTTP 请求，但不会往 QQ 发消息
  test(id, payload) {
    return api.post(`/v1/api-rules/${id}/test`, payload)
  },
}
