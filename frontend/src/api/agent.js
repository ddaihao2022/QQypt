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
}
