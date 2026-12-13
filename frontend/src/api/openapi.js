import api from './index'

// 自定义 API — 出站通道：平台签发密钥，外部系统调它发消息
// 对外调用端点用 X-API-Key 鉴权，不用 JWT（见页面里的调用示例）
export const openapiApi = {
  keys() {
    return api.get('/v1/openapi/keys')
  },
  // 密钥只在创建时返回一次
  createKey(data) {
    return api.post('/v1/openapi/keys', data)
  },
  updateKey(id, data) {
    return api.patch(`/v1/openapi/keys/${id}`, data)
  },
  removeKey(id) {
    return api.delete(`/v1/openapi/keys/${id}`)
  },
  logs(params) {
    return api.get('/v1/openapi/logs', { params })
  },
}
