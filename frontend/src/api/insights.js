import api from './index'

// 运营洞察：登录日志、审计日志、排行榜、更新日志、机器人资料历史
export const insightsApi = {
  // ===== 登录日志（含失败尝试）=====
  loginLogs(params) {
    return api.get('/v1/admin/login-logs', { params })
  },

  // ===== 审计日志（权限变更、插件审核等敏感操作）=====
  auditLogs(params) {
    return api.get('/v1/admin/audit-logs', { params })
  },

  // ===== 排行榜：metric = send | receive | bots | installs =====
  rankings(params) {
    return api.get('/v1/admin/rankings', { params })
  },

  // ===== 更新日志（管理端）=====
  updateLogs(params) {
    return api.get('/v1/admin/update-logs', { params })
  },
  createUpdateLog(data) {
    return api.post('/v1/admin/update-logs', data)
  },
  removeUpdateLog(id) {
    return api.delete(`/v1/admin/update-logs/${id}`)
  },

  // ===== 更新日志（公开，不需要登录）=====
  publicUpdates(limit = 20) {
    return api.get('/v1/insights/updates', { params: { limit } })
  },

  // ===== 机器人资料变更历史 =====
  profileHistory(botId, limit = 50) {
    return api.get('/v1/insights/profile-history', { params: { bot_id: botId, limit } })
  },
}
