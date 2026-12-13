import api from './index'

// 消息预设：键盘 / Markdown / 图文卡片的可复用模板
export const presetsApi = {
  // kind: keyboard | markdown | card，不传返回全部（内置的在前）
  list(kind) {
    return api.get('/v1/presets', { params: kind ? { kind } : {} })
  },
  create(data) {
    return api.post('/v1/presets', data)
  },
  update(id, data) {
    return api.patch(`/v1/presets/${id}`, data)
  },
  remove(id) {
    return api.delete(`/v1/presets/${id}`)
  },
  markUsed(id) {
    return api.post(`/v1/presets/${id}/use`)
  },
}
