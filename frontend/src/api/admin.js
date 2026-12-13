import api from './index'

// 管理后台接口。所有方法都要管理员身份。
export const adminApi = {
  // ===== 仪表盘 =====
  // { users:{total,new_today,active}, bots:{total,active,websocket,callback_verified},
  //   plugins:{total,pending,online,installs}, events:{today,failed_today},
  //   message_trend:[{day,received,sent}], event_distribution:[{event_type,count}],
  //   recent_events:[...] }
  dashboard() {
    return api.get('/v1/admin/dashboard')
  },

  // ===== 用户 =====
  // { total, items:[{id,username,email,role,balance,is_active,bot_count,created_at}] }
  listUsers(params) {
    return api.get('/v1/admin/users', { params })
  },
  // { role?, balance?, is_active? } —— 后端会拒绝「取消自己的管理员」「禁用自己」
  updateUser(id, data) {
    return api.patch(`/v1/admin/users/${id}`, data)
  },
  removeUser(id) {
    return api.delete(`/v1/admin/users/${id}`)
  },

  // ===== 机器人（跨用户总览）=====
  // { total, items:[{id,user_id,owner,appid,name,remark,status,transport,
  //   ws_status,callback_verified,message_received,message_sent,last_event_at,last_error,created_at}] }
  listBots(params) {
    return api.get('/v1/admin/bots', { params })
  },
  // { status: 'active'|'inactive'|'trial'|'expired' }
  updateBot(id, data) {
    return api.patch(`/v1/admin/bots/${id}`, data)
  },
  removeBot(id) {
    return api.delete(`/v1/admin/bots/${id}`)
  },

  // ===== 插件审核 =====
  // params: { status?: 'reviewing'|'online'|'offline'|'rejected', skip, limit }
  listPlugins(params) {
    return api.get('/v1/admin/plugins', { params })
  },
  approvePlugin(id) {
    return api.post(`/v1/admin/plugins/${id}/approve`)
  },
  // 后端要求 reason 必填（1-500 字）
  rejectPlugin(id, reason) {
    return api.post(`/v1/admin/plugins/${id}/reject`, { reason })
  },
  // { status: 'online'|'offline'|'reviewing' } —— 手动上下架
  updatePlugin(id, data) {
    return api.patch(`/v1/admin/plugins/${id}`, data)
  },

  // ===== 全局事件 =====
  // params: { bot_id?, event_type?, status?, skip, limit }
  listEvents(params) {
    return api.get('/v1/admin/events', { params })
  },

  // ===== 公告 =====
  listAnnouncements(params) {
    return api.get('/v1/admin/announcements', { params })
  },
  createAnnouncement(data) {
    return api.post('/v1/admin/announcements', data)
  },
  removeAnnouncement(id) {
    return api.delete(`/v1/admin/announcements/${id}`)
  },

  // ===== 系统配置（KV）=====
  // { site_name, icp_number, allow_register }
  getConfig() {
    return api.get('/v1/admin/config')
  },
  updateConfig(data) {
    return api.patch('/v1/admin/config', data)
  },

  // ===== 平台级敏感词（对所有机器人生效，先于用户自己的规则）=====
  listGlobalFilters() {
    return api.get('/v1/admin/global-filters')
  },
  createGlobalFilter(data) {
    return api.post('/v1/admin/global-filters', data)
  },
  updateGlobalFilter(id, data) {
    return api.patch(`/v1/admin/global-filters/${id}`, data)
  },
  removeGlobalFilter(id) {
    return api.delete(`/v1/admin/global-filters/${id}`)
  },

  // ===== 管理员权限（RBAC）=====
  // 超级管理员 = admin 角色且没有任何权限记录
  listModerators() {
    return api.get('/v1/admin/moderators')
  },
  // { scopes, groups:[{name, scopes:[{key,label}]}] }
  moderatorScopes() {
    return api.get('/v1/admin/moderators/scopes')
  },
  // { super: bool, scopes: [], labels: {} }
  myPermissions() {
    return api.get('/v1/admin/moderators/my-permissions')
  },
  // 只有超管能改；空数组表示收窄为无任何权限
  setPermissions(userId, scopes) {
    return api.put(`/v1/admin/moderators/${userId}/permissions`, { scopes })
  },
  // 清空记录 → 恢复成超管
  resetPermissions(userId) {
    return api.delete(`/v1/admin/moderators/${userId}/permissions`)
  },

  // ===== 风控：封禁 / 解封 =====
  // { reason, days } — days=0 表示永久
  banUser(userId, data) {
    return api.post(`/v1/admin/users/${userId}/ban`, data)
  },
  unbanUser(userId) {
    return api.post(`/v1/admin/users/${userId}/unban`)
  },

  // ===== API 密钥审核 =====
  listApiKeys(params) {
    return api.get('/v1/admin/api-keys', { params })
  },
  approveApiKey(id, note = '') {
    return api.post(`/v1/admin/api-keys/${id}/approve`, { note })
  },
  rejectApiKey(id, note = '') {
    return api.post(`/v1/admin/api-keys/${id}/reject`, { note })
  },

  // ===== API 调试：代机器人发一条，看 QQ 侧真实返回 =====
  apiDebug(data) {
    return api.post('/v1/admin/api-debug', data)
  },
}
