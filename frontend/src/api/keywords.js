import api from './index'

export const keywordsApi = {
  // ===== 快捷回复 =====
  list(botId) {
    return api.get('/v1/keywords/replies', { params: { bot_id: botId } })
  },
  create(data) {
    return api.post('/v1/keywords/replies', data)
  },
  update(id, data) {
    return api.patch(`/v1/keywords/replies/${id}`, data)
  },
  remove(id) {
    return api.delete(`/v1/keywords/replies/${id}`)
  },

  // ===== 敏感词 =====
  filterList(botId) {
    return api.get('/v1/keywords/filters', { params: { bot_id: botId } })
  },
  filterCreate(data) {
    return api.post('/v1/keywords/filters', data)
  },
  filterUpdate(id, data) {
    return api.patch(`/v1/keywords/filters/${id}`, data)
  },
  filterRemove(id) {
    return api.delete(`/v1/keywords/filters/${id}`)
  },

  // ===== 规则测试：这段话会命中哪条、过滤成什么 =====
  test(botId, text, scene = 'group') {
    return api.post('/v1/keywords/test', { bot_id: botId, text, scene })
  },
}
