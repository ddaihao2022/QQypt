import api from './index'

// 内置 AI 对话：机器人级配置 + 账号级额度
export const aiChatApi = {
  // ===== 机器人配置 =====
  getConfig(botId) {
    return api.get(`/v1/bots/${botId}/ai`)
  },
  saveConfig(botId, data) {
    return api.put(`/v1/bots/${botId}/ai`, data)
  },
  // 试跑：真调一次上游，不扣额度（每分钟 5 次）
  test(botId, text) {
    return api.post(`/v1/bots/${botId}/ai/test`, { text })
  },

  // ===== 人设与知识库 =====
  personas() {
    return api.get('/v1/ai/personas')
  },
  listKnowledge(botId) {
    return api.get(`/v1/bots/${botId}/ai/knowledge`)
  },
  uploadKnowledge(botId, file) {
    const form = new FormData()
    form.append('file', file)
    return api.post(`/v1/bots/${botId}/ai/knowledge`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    })
  },
  // 一次传多个文件（同一个字段名 files 重复 append）
  uploadKnowledgeBatch(botId, files) {
    const form = new FormData()
    for (const f of files) form.append('files', f)
    return api.post(`/v1/bots/${botId}/ai/knowledge/batch`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 180000,
    })
  },
  deleteKnowledge(botId, fileId) {
    return api.delete(`/v1/bots/${botId}/ai/knowledge/${fileId}`)
  },

  // ===== AI 索引（用 LLM 给分块补同义词）=====
  indexStatus(botId) {
    return api.get(`/v1/bots/${botId}/ai/knowledge/index/status`)
  },
  buildIndex(botId, limit = 6) {
    return api.post(`/v1/bots/${botId}/ai/knowledge/index`, null, {
      params: { limit },
      timeout: 120000,
    })
  },
  resetIndex(botId) {
    return api.post(`/v1/bots/${botId}/ai/knowledge/index/reset`)
  },

  // ===== 账号额度 =====
  account() {
    return api.get('/v1/ai/account')
  },
  // 侧栏总览：额度 + 每台机器人的开关状态（一次拿全，不用 N+1）
  overview() {
    return api.get('/v1/ai/overview')
  },
  models() {
    return api.get('/v1/ai/models')
  },
  packs() {
    return api.get('/v1/ai/packs')
  },
  // 下单买额度包：直接拿支付信息（二维码/跳转），不要求先充钱包
  buyPack(packId, quantity = 1, channel = 'alipay') {
    return api.post(`/v1/ai/packs/${packId}/buy`, { quantity, channel })
  },
  logs(params) {
    return api.get('/v1/ai/logs', { params })
  },

  // ===== 管理端：内容审计 =====
  adminConversations(params) {
    return api.get('/v1/admin/ai/conversations', { params })
  },
}

// 折合 token 的展示：1234567 → 123.5 万
export const formatTokens = (n) => {
  const v = Number(n || 0)
  if (v >= 100_000_000) return `${(v / 100_000_000).toFixed(2)} 亿`
  if (v >= 10_000) return `${(v / 10_000).toFixed(1)} 万`
  return String(v)
}
