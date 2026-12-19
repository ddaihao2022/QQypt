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
  // ===== 人工接管与通知（飞书机器人 / 邮件）=====
  getHandoff(botId) {
    return api.get(`/v1/bots/${botId}/ai/handoff`)
  },
  saveHandoff(botId, data) {
    return api.put(`/v1/bots/${botId}/ai/handoff`, data)
  },
  testHandoff(botId) {
    return api.post(`/v1/bots/${botId}/ai/handoff/test`)
  },

  // ===== 人设与知识库 =====
  personas() {
    return api.get('/v1/ai/personas')
  },
  // ===== TokenDance 账号连接（替代旧 AI 额度购买）=====
  tokendanceStatus() {
    return api.get('/v1/ai/tokendance/status')
  },
  tokendanceAuthorize() {
    return api.post('/v1/ai/tokendance/authorize')
  },
  tokendanceDisconnect() {
    return api.delete('/v1/ai/tokendance')
  },
  tokendanceModels(params) {
    return api.get('/v1/ai/tokendance/models', { params })
  },
  tokendancePricing() {
    return api.get('/v1/ai/tokendance/pricing')
  },
  // ===== TokenPay：余额不足时创建充值会话，每 3 秒轮询到账后重试原请求 =====
  tokendanceCreateTopup(amount) {
    return api.post('/v1/ai/tokendance/topup/sessions', { amount })
  },
  tokendanceTopupStatus(sessionId) {
    return api.get(`/v1/ai/tokendance/topup/sessions/${encodeURIComponent(sessionId)}`)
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
  // 单份资料的启停：停用后立即不参与检索/全量拼接，索引与 FAQ 保留，重新启用无需重建
  updateKnowledge(botId, fileId, data) {
    return api.patch(`/v1/bots/${botId}/ai/knowledge/${fileId}`, data)
  },

  // ===== AI 索引（向量 / 关键词标签）与 FAQ =====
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
  // 生成一批 FAQ（每块最多生成几条问法），前端循环调用直到 remaining=0
  generateFaq(botId, limit = 3) {
    return api.post(`/v1/bots/${botId}/ai/knowledge/faq`, null, {
      params: { limit },
      timeout: 120000,
    })
  },

  // ===== 知识库质量报表（命中率 / 准确率 / 成本 / 最近问答）=====
  knowledgeReport(params) {
    // silent：后端未上线或暂无数据时由报表页自己展示空态/错误提示，不弹全局报错
    return api.get('/v1/ai/reports/knowledge', { params, silent: true })
  },
  // 兼容别名：按「动作 + 资源」命名的调用方
  reportKnowledge(params) {
    return api.get('/v1/ai/reports/knowledge', { params, silent: true })
  },
  setAnswerFeedback(logId, label, note) {
    const body = { label }
    if (note !== undefined && note !== null) body.note = note
    return api.post(`/v1/ai/logs/${logId}/feedback`, body)
  },
  clearAnswerFeedback(logId) {
    return api.delete(`/v1/ai/logs/${logId}/feedback`)
  },

  // ===== 知识盲区雷达：聚合+列表、状态更新 =====
  listGaps(params) {
    // silent：后端未上线或暂无数据时由页面自己展示空态/错误提示，不弹全局报错
    return api.get('/v1/ai/knowledge/gaps', { params, silent: true })
  },
  updateGapStatus(id, data) {
    return api.patch(`/v1/ai/knowledge/gaps/${id}`, data)
  },

  // ===== 账号额度 =====
  account() {
    return api.get('/v1/ai/account')
  },
  // 侧栏总览：每台机器人的开关状态（一次拿全，不用 N+1）
  overview() {
    return api.get('/v1/ai/overview')
  },
  models() {
    return api.get('/v1/ai/models')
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
