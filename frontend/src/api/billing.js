import api from './index'

// 资金：钱包、订单、卡密、配额包、代理
export const billingApi = {
  // ===== 钱包 =====
  wallet() {
    return api.get('/v1/billing/wallet')
  },
  ledger(params) {
    return api.get('/v1/billing/ledger', { params })
  },
  // 账户共享额度（同一账户下所有机器人共用的消息额度池）
  // silent：端点刚上线/尚未部署时不要拿红色 toast 打扰用户，由调用方降级显示 0
  accountQuota() {
    return api.get('/v1/billing/quota', { silent: true })
  },

  // ===== 商品 =====
  packages() {
    return api.get('/v1/billing/packages')
  },
  levels() {
    return api.get('/v1/billing/agent/levels')
  },

  // ===== 套餐（包月 / 包年）=====
  plans() {
    return api.get('/v1/billing/plans')
  },
  subscribe(planId, data) {
    return api.post(`/v1/billing/plans/${planId}/subscribe`, data)
  },
  // ===== 订单 =====
  // 商城直付：一次下单，直接拿到「怎么付」（余额当场扣 / 扫码 / 跳转 / 人工）
  //   body: { kind: 'quota_package'|'agent_upgrade', target_id, bot_id?, channel }
  //   channel: 'alipay' | 'wxpay' | 'qqpay' | 'balance'
  // silent：402 余额不足（detail 带差额）与端点未上线都由页面在弹窗里讲清楚，
  //         不要额外弹一句盖住弹窗的红 toast。
  checkout(data) {
    return api.post('/v1/billing/checkout', data, { silent: true })
  },
  // 站内支付：一步下单 + 拿二维码/跳转（不再「先建单再去账单支付」）
  recharge(data) {
    return api.post('/v1/billing/recharge', data)
  },
  // 待支付订单续付（刷新页面/换通道）
  payIntent(id, data) {
    return api.post(`/v1/billing/orders/${id}/pay-intent`, data)
  },
  order(id) {
    return api.get(`/v1/billing/orders/${id}`)
  },
  createOrder(data) {
    return api.post('/v1/billing/orders', data)
  },
  payOrder(id, provider = 'yipay', channel) {
    return api.post(`/v1/billing/orders/${id}/pay`, { provider, channel })
  },
  // 用钱包余额付这一单（套餐 / 续费 / 配额包都行），余额不足返回 400 与差额
  payWithBalance(id) {
    return api.post(`/v1/billing/orders/${id}/pay-with-balance`)
  },
  orders(params) {
    return api.get('/v1/billing/orders', { params })
  },

  // ===== 卡密 =====
  redeem(code) {
    return api.post('/v1/billing/cards/redeem', { code })
  },

  // ===== 管理侧 =====
  admin: {
    orders(params) {
      return api.get('/v1/admin/billing/orders', { params })
    },
    confirmOrder(id) {
      return api.post(`/v1/admin/billing/orders/${id}/confirm`)
    },
    cancelOrder(id) {
      return api.post(`/v1/admin/billing/orders/${id}/cancel`)
    },
    packages() {
      return api.get('/v1/admin/billing/packages')
    },
    createPackage(data) {
      return api.post('/v1/admin/billing/packages', data)
    },
    updatePackage(id, data) {
      return api.patch(`/v1/admin/billing/packages/${id}`, data)
    },
    removePackage(id) {
      return api.delete(`/v1/admin/billing/packages/${id}`)
    },
    levels() {
      return api.get('/v1/admin/billing/agent/levels')
    },
    createLevel(data) {
      return api.post('/v1/admin/billing/agent/levels', data)
    },
    cards(params) {
      return api.get('/v1/admin/billing/agent/cards', { params })
    },
    generateCards(data) {
      return api.post('/v1/admin/billing/agent/cards', data)
    },
    adjust(data) {
      return api.post('/v1/admin/billing/adjust', data)
    },
    // 调额度前先看清目标：钱包、AI 额度、名下机器人配额
    adjustTarget(userId) {
      return api.get('/v1/admin/billing/adjust/target', { params: { user_id: userId } })
    },
    ledger(params) {
      return api.get('/v1/admin/billing/ledger', { params })
    },
  },
}
