import api from './index'

export const agentApi = {
  // 检查代理状态
  checkStatus() {
    return api.get('/v1/agent/check-status')
  },

  // 获取代理等级列表
  getLevels() {
    return api.get('/v1/agent/levels')
  },

  // 获取我的代理卡密
  getMyCards(params) {
    return api.get('/v1/agent/cards', { params })
  },

  // 创建卡密
  createCard(data) {
    return api.post('/v1/agent/cards', data)
  },

  // 兑换卡密
  redeemCard(code) {
    return api.post('/v1/agent/cards/redeem', { code })
  },

  // 获取余额日志
  getBalanceLogs(params) {
    return api.get('/v1/agent/balance-logs', { params })
  },

  // 获取下级用户列表
  getSubUsers(params) {
    return api.get('/v1/agent/sub-users', { params })
  },

  // 获取代理设置
  getSettings() {
    return api.get('/v1/agent/settings')
  },

  // ===== 代理中心（本轮新增）=====
  // 等级 / 折扣 / 分成比例 / 邀请码 / 邀请人数 / 成交额 / 累计佣金 / 最近分成
  // silent：端点刚上线或尚未部署时不要弹红色 toast，由页面降级成空态 + 一句人话
  me() {
    return api.get('/v1/agent/me', { silent: true })
  },

  // 分成流水（分页）：?skip=&limit=
  commissions(params) {
    return api.get('/v1/agent/commissions', { params, silent: true })
  },

  // 懒生成 / 重置自己的邀请码（返回 invite_code）
  createInviteCode() {
    return api.post('/v1/agent/invite-code', {}, { silent: true })
  },

  // ===== 管理端 =====
  // 代理列表：用户名 / 等级 / 邀请人数 / 成交额 / 累计佣金
  adminList(params) {
    return api.get('/v1/admin/agents', { params, silent: true })
  },

  // 管理端等级表（代理中心后台只读展示用，写入仍然走资金管理页）
  adminLevels() {
    return api.get('/v1/admin/billing/agent/levels', { silent: true })
  },
}
