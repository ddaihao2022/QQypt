import api from './index'

// 入站转发：机器人收到消息时，平台 POST 到你自己的接口
export const forwardsApi = {
  list(botId) {
    return api.get('/v1/webhook/forwards', { params: { bot_id: botId } })
  },
  create(botId, data) {
    return api.post('/v1/webhook/forwards', data, { params: { bot_id: botId } })
  },
  update(id, data) {
    return api.patch(`/v1/webhook/forwards/${id}`, data)
  },
  remove(id) {
    return api.delete(`/v1/webhook/forwards/${id}`)
  },
  // 给目标地址发一条样例消息，先确认接口能收
  test(id) {
    return api.post(`/v1/webhook/forwards/${id}/test`)
  },
}
