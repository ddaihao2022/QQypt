import api from './index'

// 交互式会话：拉会话线程、以机器人身份发消息
export const chatApi = {
  // { scene, items:[{target, target_label, last_message, last_at, message_count, ...}] }
  conversations(params) {
    return api.get('/v1/chat/conversations', { params })
  },
  // { scene, target, items:[{direction, content, ...}], next_before_at }
  messages(params) {
    return api.get('/v1/chat/messages', { params })
  },
  targets(params) {
    return api.get('/v1/chat/targets', { params })
  },
  // 已读：游标由服务端取「该会话最新一条入站事件」，这里只报哪个会话被读了
  read(data) {
    return api.post('/v1/chat/read', data)
  },
  // 智能发送：不用传 msg_id，后端自己决定主动还是引用最近一条
  send(data) {
    return api.post('/v1/chat/send', data)
  },
  // SSE：EventSource 不能带 header，token 走查询参数（后端同样用 JWT 校验）
  streamUrl(botId, scene, token) {
    const q = new URLSearchParams({
      bot_id: String(botId),
      scene: scene || 'all',
      token: token || '',
    })
    return `/api/v1/chat/stream?${q.toString()}`
  },
}
