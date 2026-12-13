import api from './index'

// 在线函数：用户写 handle(ctx)，平台在隔离子进程里执行
export const functionsApi = {
  list(botId) {
    return api.get('/v1/functions', { params: { bot_id: botId } })
  },
  get(id) {
    return api.get(`/v1/functions/${id}`)
  },
  create(data) {
    return api.post('/v1/functions', data)
  },
  update(id, data) {
    return api.patch(`/v1/functions/${id}`, data)
  },
  remove(id) {
    return api.delete(`/v1/functions/${id}`)
  },
  // 直接跑一次，看返回和报错
  run(id, payload) {
    return api.post(`/v1/functions/${id}/run`, payload || {})
  },
}
