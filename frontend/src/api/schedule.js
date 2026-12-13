import api from './index'

// 定时消息：interval / daily / cron 三种排期，主动推送到群或单聊
export const scheduleApi = {
  list(botId) {
    return api.get('/v1/schedule', { params: { bot_id: botId } })
  },
  create(data) {
    return api.post('/v1/schedule', data)
  },
  update(id, data) {
    return api.patch(`/v1/schedule/${id}`, data)
  },
  remove(id) {
    return api.delete(`/v1/schedule/${id}`)
  },
  // 立即执行一次（不影响原有排期）
  run(id) {
    return api.post(`/v1/schedule/${id}/run`)
  },
  toggle(id, enabled) {
    return api.post(`/v1/schedule/${id}/toggle`, { enabled })
  },
}
