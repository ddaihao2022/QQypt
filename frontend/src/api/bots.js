import api from './index'

// 机器人：绑定、通道（Webhook / WebSocket）、事件订阅、消息记录、配额
export const botsApi = {
  list(params) {
    return api.get('/v1/bots', { params })
  },

  get(id) {
    return api.get(`/v1/bots/${id}`)
  },

  // 绑定：{ appid, secret, remark, skip_verify }
  bind(data) {
    return api.post('/v1/bots', data)
  },

  // 局部更新：remark / secret / status
  update(id, data) {
    return api.patch(`/v1/bots/${id}`, data)
  },

  remove(id) {
    return api.delete(`/v1/bots/${id}`)
  },

  // 重新校验凭据并刷新昵称头像
  verify(id) {
    return api.post(`/v1/bots/${id}/verify`)
  },

  quota(id) {
    return api.get(`/v1/bots/${id}/quota`)
  },

  // 消息记录：{ total, events[] }
  events(id, params) {
    return api.get(`/v1/bots/${id}/events`, { params })
  },

  // 回调地址模板
  callbackTemplate() {
    return api.get('/v1/bots/callback-template')
  },

  // 切换接入通道：{ transport: 'webhook'|'websocket', intents?: string[], auto_start?: bool }
  setTransport(id, data) {
    return api.patch(`/v1/bots/${id}/transport`, data)
  },

  // 网关状态：status / intents_detail / callback_port_ok
  gateway(id) {
    return api.get(`/v1/bots/${id}/gateway`)
  },

  // action: start | stop | restart
  gatewayAction(id, action) {
    return api.post(`/v1/bots/${id}/gateway/${action}`)
  },

  // { subscribed[], all_events, available[] }
  subscriptions(id) {
    return api.get(`/v1/bots/${id}/subscriptions`)
  },

  // events 传空数组表示订阅全部
  setSubscriptions(id, events) {
    return api.put(`/v1/bots/${id}/subscriptions`, { events })
  },

  /* ------------------------------ 群管理 ------------------------------ */
  // 群管理类接口要求机器人已进群且是群管理员，失败时后端 detail 里带 QQ 错误码

  groupInfo(id, groupOpenid) {
    return api.get(`/v1/bots/${id}/groups/${groupOpenid}/info`)
  },

  // { limit, offset }
  groupMembers(id, groupOpenid, params) {
    return api.get(`/v1/bots/${id}/groups/${groupOpenid}/members`, { params })
  },

  groupMember(id, groupOpenid, memberOpenid) {
    return api.get(`/v1/bots/${id}/groups/${groupOpenid}/members/${memberOpenid}`)
  },

  // { member_openids: [], reject_future?: bool }
  removeGroupMembers(id, groupOpenid, data) {
    return api.delete(`/v1/bots/${id}/groups/${groupOpenid}/members`, { data })
  },

  groupBlacklist(id, groupOpenid, params) {
    return api.get(`/v1/bots/${id}/groups/${groupOpenid}/blacklist`, { params })
  },

  addGroupBlacklist(id, groupOpenid, memberOpenids) {
    return api.post(`/v1/bots/${id}/groups/${groupOpenid}/blacklist`, {
      member_openids: memberOpenids,
    })
  },

  removeGroupBlacklist(id, groupOpenid, memberOpenids) {
    return api.delete(`/v1/bots/${id}/groups/${groupOpenid}/blacklist`, {
      data: { member_openids: memberOpenids },
    })
  },

  // mute_seconds 传 0 表示解除禁言
  muteGroupMember(id, groupOpenid, data) {
    return api.post(`/v1/bots/${id}/groups/${groupOpenid}/mute`, data)
  },

  // { limit, cursor }
  joinRequests(id, groupOpenid, params) {
    return api.get(`/v1/bots/${id}/groups/${groupOpenid}/join-requests`, { params })
  },

  // { approve: bool, reason?: string }
  approveJoinRequest(id, groupOpenid, requestId, data) {
    return api.post(
      `/v1/bots/${id}/groups/${groupOpenid}/join-requests/${requestId}/approve`,
      data,
    )
  },

  /* ---------------------------- 批量操作 ---------------------------- */

  // { items: [{ appid, secret, remark?, transport? }], skip_verify?, transport? }
  batchImport(data) {
    return api.post('/v1/bots/batch-import', data)
  },

  // { bot_ids: [] }
  batchVerify(botIds) {
    return api.post('/v1/bots/batch-verify', { bot_ids: botIds })
  },

  // { items: [{ bot_id, secret }] }
  batchResetSecret(items) {
    return api.post('/v1/bots/batch-reset-secret', { items })
  },

  // { bot_ids: [], ip_whitelist }
  batchIpWhitelist(botIds, ipWhitelist) {
    return api.patch('/v1/bots/batch-ip-whitelist', {
      bot_ids: botIds,
      ip_whitelist: ipWhitelist,
    })
  },

  getIpWhitelist(id) {
    return api.get(`/v1/bots/${id}/ip-whitelist`)
  },

  setIpWhitelist(id, ipWhitelist) {
    return api.put(`/v1/bots/${id}/ip-whitelist`, { ip_whitelist: ipWhitelist })
  },
}
