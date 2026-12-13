import api from './index'

// 运营增强：欢迎语、消息尾巴、发送日志
export const opsApi = {
  // ===== 欢迎语 =====
  listWelcome(botId) {
    return api.get('/v1/ops/welcome', { params: { bot_id: botId } })
  },
  createWelcome(data) {
    return api.post('/v1/ops/welcome', data)
  },
  updateWelcome(id, data) {
    return api.patch(`/v1/ops/welcome/${id}`, data)
  },
  removeWelcome(id) {
    return api.delete(`/v1/ops/welcome/${id}`)
  },

  // ===== 消息尾巴（一个机器人一条，upsert）=====
  getTail(botId) {
    return api.get('/v1/ops/tail', { params: { bot_id: botId } })
  },
  saveTail(botId, data) {
    return api.put('/v1/ops/tail', data, { params: { bot_id: botId } })
  },

  // ===== 发送日志 =====
  sendLogs(params) {
    return api.get('/v1/ops/send-logs', { params })
  },
}
