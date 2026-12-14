<template>
  <div>
    <PageHeader title="商城" subtitle="额度包长期有效 · 支付宝 / 微信 / 余额直接支付，付完自动到账">
      <template #extra>
        <a-select
          v-model:value="botId"
          style="width: 260px"
          placeholder="选择机器人（买机器人专属额度包用）"
          :options="botOptions"
        />
        <a-button :loading="loading" @click="load">刷新</a-button>
      </template>
    </PageHeader>

    <a-alert
      type="info"
      show-icon
      style="margin-bottom: 16px"
      message="点「立即购买」直接在弹窗里付款，扫码付完自动到账"
      description="支持支付宝、微信扫码与余额支付；余额不够可以先去「钱包」充值。额度包长期有效，不按天回收。"
    />

    <!-- 账户共享额度：账户下所有机器人共用一个池，一次发送只扣一个池 -->
    <div class="quota-bar">
      <div class="quota-main">
        <span class="quota-label">当前账户共享额度剩余</span>
        <span class="quota-value">{{ accountQuota.balance.toLocaleString() }} 条</span>
        <span class="quota-sub">所有机器人通用 · 不重复扣费 · 长期有效、不过期</span>
      </div>
      <div class="quota-side">
        累计发放 {{ accountQuota.total_granted.toLocaleString() }} 条 · 已用
        {{ accountQuota.total_used.toLocaleString() }} 条
      </div>
    </div>

    <!-- 扣费顺序是固定语义，直接写出来比藏进 tooltip 好懂 -->
    <p class="section-order">
      扣费顺序：机器人专属额度 → 账户共享额度，一笔只扣一个池（不会重复扣费）
    </p>
    <template v-for="section in pkgSections" :key="section.scope">
      <h3 class="section">
        {{ section.title }}
        <a-tag v-if="section.scope === 'account'" color="blue" class="section-tag">
          所有机器人通用 · 不重复扣费
        </a-tag>
      </h3>
      <p class="section-note">{{ section.note }}</p>
      <a-empty v-if="!section.items.length && !loading" :description="section.empty" />
      <a-row v-else :gutter="[16, 16]">
        <a-col v-for="p in section.items" :key="p.id" :xs="24" :md="12" :xl="8">
          <a-card size="small" hoverable :class="{ 'pkg-shared': section.scope === 'account' }">
            <div class="pkg-name">{{ p.name }}</div>
            <div class="pkg-price">¥ {{ p.price.toFixed(2) }}</div>
            <div class="pkg-meta">额度 +{{ p.messages.toLocaleString() }} 条</div>
            <!-- 契约：额度包一律不过期（旧的「有效期跟随订阅到期日」已废弃） -->
            <div class="pkg-meta pkg-validity">长期有效 / 不过期</div>
            <div class="pkg-meta pkg-can-send">买了就能发：套餐额度用尽也不影响</div>
            <div v-if="p.description" class="muted">{{ p.description }}</div>
            <a-button
              type="primary"
              block
              style="margin-top: 12px"
              @click="buyPackage(p)"
            >
              立即购买
            </a-button>
          </a-card>
        </a-col>
      </a-row>
    </template>

    <h3 class="section" style="margin-top: 28px">代理等级</h3>
    <a-empty v-if="!levels.length && !loading" description="还没有开放代理等级" />
    <a-row v-else :gutter="[16, 16]">
      <a-col v-for="l in levels" :key="l.id" :xs="24" :md="12" :xl="8">
        <a-card size="small" hoverable :class="{ current: wallet.agent_level_id === l.id }">
          <template #title>
            <a-space>
              <span>{{ l.name }}</span>
              <a-tag v-if="wallet.agent_level_id === l.id" color="green">当前等级</a-tag>
            </a-space>
          </template>
          <div class="pkg-price">¥ {{ l.price.toFixed(2) }}</div>
          <div class="pkg-meta">
            下单折扣 {{ (l.discount * 10).toFixed(1) }} 折 · 分成 {{ (l.commission_rate * 100).toFixed(0) }}%
          </div>
          <a-button
            type="primary"
            block
            style="margin-top: 12px"
            :disabled="wallet.agent_level_id === l.id"
            @click="buyLevel(l)"
          >
            {{ wallet.agent_level_id === l.id ? '已是该等级' : '立即购买' }}
          </a-button>
        </a-card>
      </a-col>
    </a-row>

    <!-- 直付弹窗：选方式 → 扫码/跳转/人工，余额支付当场到账 -->
    <a-modal
      v-model:open="payOpen"
      :width="460"
      :footer="null"
      :mask-closable="false"
      class="pay-modal"
      :title="payTitle"
      @cancel="closePay"
    >
      <!-- ① 三选一：支付宝 / 微信 / 余额 -->
      <div v-if="payStage === 'choose'">
        <div class="pay-head">
          <div class="pay-amount">¥ {{ payPrice.toFixed(2) }}</div>
          <div class="pay-target">
            {{ payTarget ? payTarget.title : '' }}
            <span v-if="payTarget && payTarget.scopeLabel" class="muted">
              · {{ payTarget.scopeLabel }}
            </span>
          </div>
        </div>

        <div class="channels">
          <button
            v-for="item in payChannels"
            :key="item.value"
            type="button"
            class="channel"
            :class="{
              active: payChannel === item.value,
              off: item.value === 'balance' && !balanceEnough,
            }"
            :disabled="item.value === 'balance' && !balanceEnough"
            @click="payChannel = item.value"
          >
            <component :is="item.icon" class="channel-icon" :style="{ color: item.color }" />
            <span class="channel-name">{{ item.label }}</span>
            <span v-if="payChannel === item.value" class="channel-check">✓</span>
          </button>
        </div>

        <!-- 余额够不够直接摊开讲，别等点了才知道 -->
        <div class="balance-line" :class="{ short: !balanceEnough }">
          <span>
            当前余额 ¥{{ walletBalance.toFixed(2) }}，本单 ¥{{ payPrice.toFixed(2) }}
          </span>
          <a v-if="!balanceEnough" class="balance-link" @click="goWallet">去钱包充值</a>
          <span v-else class="balance-ok">余额足够，可直接扣款</span>
        </div>

        <a-alert
          v-if="payNotice"
          :type="shortage > 0 ? 'warning' : 'error'"
          show-icon
          class="pay-alert"
          :message="payNotice"
        >
          <template #action>
            <a-button v-if="shortage > 0" type="link" size="small" @click="goWallet">
              去充值
            </a-button>
          </template>
        </a-alert>

        <a-button
          type="primary"
          size="large"
          block
          class="pay-btn"
          :loading="placing"
          :disabled="payChannel === 'balance' && !balanceEnough"
          @click="submitPay"
        >
          {{ payChannel === 'balance' ? `余额支付 ¥ ${payPrice.toFixed(2)}` : `去支付 ¥ ${payPrice.toFixed(2)}` }}
        </a-button>
        <p class="pay-hint">金额以前端展示为参考、以后端结算为准（代理折扣自动生效）。</p>
      </div>

      <!-- ② 扫码：二维码 + 轮询到账 -->
      <div v-else-if="payStage === 'qrcode'">
        <div class="pay-head">
          <div class="pay-amount">¥ {{ payAmount.toFixed(2) }}</div>
          <div class="pay-channel">
            <a-tag :color="payInfo.channel === 'wxpay' ? 'green' : 'blue'">
              {{ channelLabel(payInfo.channel) }}
            </a-tag>
            <span class="muted">订单 {{ payInfo.order_no || '-' }}</span>
          </div>
        </div>

        <div class="qr-box">
          <img v-if="qrImage" :src="qrImage" alt="支付二维码" class="qr-img" />
          <a-spin v-else size="large" />
        </div>

        <p class="qr-tip">
          请用{{ channelLabel(payInfo.channel) }}扫一扫，付款后自动到账
        </p>

        <div class="state">
          <a-spin v-if="polling" size="small" />
          <span :class="paidJustNow ? 'ok' : 'muted'">
            {{ paidJustNow ? '支付成功，额度已到账' : '等待支付结果…' }}
          </span>
        </div>

        <a-alert
          v-if="payTimeout"
          type="info"
          show-icon
          class="pay-alert"
          message="还没收到支付结果，可以在钱包页继续查看"
          description="订单已经建好了：付款成功后额度会自动到账，也可以到「钱包」页的订单里继续支付。"
        />

        <a-button block class="close-btn" @click="goWallet">去钱包看订单</a-button>
      </div>

      <!-- ③ 跳转收银台 -->
      <div v-else-if="payStage === 'jump'">
        <div class="pay-head">
          <div class="pay-amount">¥ {{ payAmount.toFixed(2) }}</div>
          <div class="pay-channel">
            <a-tag>{{ channelLabel(payInfo.channel) }}</a-tag>
            <span class="muted">订单 {{ payInfo.order_no || '-' }}</span>
          </div>
        </div>
        <p class="qr-tip">{{ payInfo.message || '请在打开的页面完成支付，付完自动到账' }}</p>
        <div class="state">
          <a-spin v-if="polling" size="small" />
          <span :class="paidJustNow ? 'ok' : 'muted'">
            {{ paidJustNow ? '支付成功，额度已到账' : '等待支付结果…' }}
          </span>
        </div>
        <a-space direction="vertical" style="width: 100%; margin-top: 8px">
          <a-button type="primary" block @click="reopenPayUrl">重新打开支付页面</a-button>
          <a-button block @click="goWallet">去钱包看订单</a-button>
        </a-space>
      </div>

      <!-- ④ 人工确认（网关不可用 / 合约外状态） -->
      <div v-else>
        <a-alert
          type="info"
          show-icon
          message="订单已创建，等待客服确认"
          :description="payInfo.message || '支付通道暂时不可用，订单已创建，请联系客服确认到账。'"
        />
        <p class="muted" style="margin-top: 12px">
          订单号 {{ payInfo.order_no || '-' }} · 金额 ¥{{ payAmount.toFixed(2) }}
        </p>
        <a-button block type="primary" style="margin-top: 8px" @click="goWallet">
          去钱包看订单
        </a-button>
      </div>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import {
  AlipayCircleOutlined,
  WalletOutlined,
  WechatOutlined,
} from '@ant-design/icons-vue'
import QRCode from 'qrcode'
import { useRouter } from 'vue-router'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { billingApi } from '@/api/billing'
import { detailText } from '@/api/index'

const router = useRouter()

// 扫码支付：2 秒一次、最多 60 秒，之后交给「钱包」页自己看订单
const POLL_INTERVAL_MS = 2000
const POLL_MAX_MS = 60000

const loading = ref(false)
const bots = ref([])
const botId = ref(null)
const packages = ref([])
const levels = ref([])
const wallet = ref({ balance: 0, agent_level_id: null })
// 账户共享额度（账户下所有机器人共用一个池）；端点没上线时保持 0，不影响其它区块
const accountQuota = ref({
  balance: 0,
  total_granted: 0,
  total_used: 0,
})

// ================= 支付弹窗状态 =================
const payOpen = ref(false)
// choose：选方式；qrcode：扫码；jump：跳转；manual：订单已建等人工
const payStage = ref('choose')
const payTarget = ref(null)
const payChannel = ref('alipay')
const placing = ref(false)
const payInfo = ref({})
const qrImage = ref('')
const polling = ref(false)
const paidJustNow = ref(false)
const payTimeout = ref(false)
const payError = ref('')
// 余额不足时后端 402 带回的差额（元）
const shortage = ref(0)
let pollTimer = null
let pollStartedAt = 0

const walletBalance = computed(() => Number(wallet.value?.balance) || 0)
const payPrice = computed(() => Number(payTarget.value?.price) || 0)
const payAmount = computed(() => {
  const raw = payInfo.value?.amount
  return Number(raw === undefined || raw === null ? payPrice.value : raw) || 0
})
const balanceEnough = computed(() => walletBalance.value >= payPrice.value)
const payTitle = computed(() =>
  payTarget.value?.title ? `购买 ${payTarget.value.title}` : '确认订单',
)
// 差额优先：402 的差额要单独讲清楚，而不是只弹一句「余额不足」
const payNotice = computed(() => {
  if (shortage.value > 0) {
    return `余额不足，还差 ¥ ${shortage.value.toFixed(2)} 元（当前余额 ¥${walletBalance.value.toFixed(2)}，本单 ¥${payPrice.value.toFixed(2)}），充值后再来买。`
  }
  return payError.value
})

const payChannels = [
  { value: 'alipay', label: '支付宝', icon: AlipayCircleOutlined, color: '#1677ff' },
  { value: 'wxpay', label: '微信支付', icon: WechatOutlined, color: '#07c160' },
  { value: 'balance', label: '余额支付', icon: WalletOutlined, color: '#0b5cff' },
]

const botOptions = computed(() =>
  bots.value.map((b) => ({ label: `${b.name || b.bappid || b.appid}`, value: b.id })),
)

// 老数据没有 scope 字段：一律按「机器人专属」处理，兼容上线前的配额包
const scopeOf = (p) => (p?.scope === 'account' ? 'account' : 'bot')

const accountPackages = computed(() => packages.value.filter((p) => scopeOf(p) === 'account'))
const botPackages = computed(() => packages.value.filter((p) => scopeOf(p) === 'bot'))

// 账户共享包置顶：不用选机器人，额度进账户池
const pkgSections = computed(() => [
  {
    scope: 'account',
    title: '账户共享额度包',
    note: '额度进账户共享额度池，名下所有机器人通用；下单不用选机器人。套餐额度用尽后，这里的额度仍可继续发送（不会被套餐额度挡住）。',
    empty: '还没有可购买的账户共享额度包',
    items: accountPackages.value,
  },
  {
    scope: 'bot',
    title: '机器人专属额度包',
    note: '只给右上角选中的那一台机器人加额度，单价更便宜；发送时优先扣这一池。套餐额度用尽后，买来的额度仍可继续发送（附赠额度仍受套餐限制）。',
    empty: '还没有可购买的机器人专属额度包',
    items: botPackages.value,
  },
])

// 新端点可能还没上线：拿不到就按 0 显示，不弹错、不白屏
const loadAccountQuota = async () => {
  try {
    const { data } = await billingApi.accountQuota()
    accountQuota.value = {
      balance: Number(data?.balance) || 0,
      total_granted: Number(data?.total_granted) || 0,
      total_used: Number(data?.total_used) || 0,
    }
  } catch (e) {
    accountQuota.value = { balance: 0, total_granted: 0, total_used: 0 }
  }
}

const load = async () => {
  loading.value = true
  try {
    const [b, p, l, w] = await Promise.all([
      botsApi.list({ limit: 100 }),
      billingApi.packages(),
      billingApi.levels(),
      billingApi.wallet(),
    ])
    bots.value = b.data?.bots || []
    botId.value = botId.value || bots.value[0]?.id || null
    packages.value = (p.data || []).map((x) => ({
      ...x,
      price: Number(x.price) || 0,
      messages: Number(x.messages) || 0,
      scope: scopeOf(x),
    }))
    levels.value = (l.data || []).map((x) => ({
      ...x,
      price: Number(x.price) || 0,
      discount: Number(x.discount) || 1,
      commission_rate: Number(x.commission_rate) || 0,
    }))
    wallet.value = w.data || wallet.value
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
  await loadAccountQuota()
}

// ================= 弹窗：打开 / 关闭 / 重置 =================
const stopPolling = () => {
  polling.value = false
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

const resetPayState = () => {
  stopPolling()
  payStage.value = 'choose'
  payChannel.value = 'alipay'
  placing.value = false
  payInfo.value = {}
  qrImage.value = ''
  paidJustNow.value = false
  payTimeout.value = false
  payError.value = ''
  shortage.value = 0
}

const closePay = () => {
  resetPayState()
  payTarget.value = null
  payOpen.value = false
}

const goWallet = () => {
  closePay()
  router.push('/billing')
}

const openPay = (target) => {
  resetPayState()
  payTarget.value = target
  payOpen.value = true
}

// 账户共享包不绑机器人；机器人专属包必须带 bot_id
const buyPackage = (p) => {
  const isAccount = scopeOf(p) === 'account'
  if (!isAccount && !botId.value) {
    message.warning('请先选择机器人（机器人专属额度包要绑定一台机器人）')
    return
  }
  openPay({
    kind: 'quota_package',
    target_id: p.id,
    bot_id: isAccount ? null : botId.value,
    title: p.name,
    price: p.price,
    scopeLabel: isAccount ? '账户共享额度包' : '机器人专属额度包',
  })
}

const buyLevel = (l) => {
  if (wallet.value.agent_level_id === l.id) return
  openPay({
    kind: 'agent_upgrade',
    target_id: l.id,
    bot_id: null,
    title: l.name,
    price: l.price,
    scopeLabel: '代理等级',
  })
}

// ================= 支付：下单 / 二维码 / 轮询 =================
const channelLabel = (c) =>
  ({ alipay: '支付宝', wxpay: '微信支付', qqpay: 'QQ 钱包', balance: '余额' }[c] || c || '-')

const statusLabel = (s) =>
  ({ pending: '待支付', paid: '已支付', fulfilled: '已完成', cancelled: '已取消', refunded: '已退款' }[s] ||
  s ||
  '-')

const round2 = (n) => Math.round((Number(n) || 0) * 100) / 100

// 402 的差额可能在结构化字段里，也可能只写在一句人话里，两种都兜住
const parseShortage = (detail, price, current) => {
  if (detail && typeof detail === 'object') {
    for (const key of ['shortage', 'shortfall', 'diff', 'need', 'required']) {
      const v = Number(detail[key])
      if (Number.isFinite(v) && v > 0) return round2(v)
    }
  }
  const text = detailText(detail)
  const diff = text.match(/还差\s*([\d.]+)/) || text.match(/差\s*([\d.]+)\s*元/)
  if (diff) return round2(diff[1])
  const need = text.match(/需要\s*([\d.]+)/)
  if (need) {
    const cur = text.match(/当前\s*([\d.]+)/)
    return round2(Number(need[1]) - (cur ? Number(cur[1]) : Number(current) || 0))
  }
  return round2(Math.max(0, Number(price) - (Number(current) || 0)))
}

const applyCheckoutError = (err) => {
  const status = err?.response?.status
  const detail = err?.response?.data?.detail
  const text = detailText(detail)

  // 余额不足：402（新契约），老后端是 400 + 一句话，都按差额处理
  const balanceRelated = payChannel.value === 'balance' || /余额/.test(text)
  if ((status === 402 || status === 400) && balanceRelated) {
    shortage.value = parseShortage(detail, payPrice.value, walletBalance.value)
    payError.value = text || '余额不足，请先充值'
    return
  }
  // 端点还没上线：给一句人话，不要白屏也不要未捕获异常
  if (status === 401) {
    payError.value = '登录已过期，请重新登录后再试'
    return
  }
  if (status === 404 || status === 405 || status === 501) {
    payError.value = text || '商城直付接口还在上线中（404）；可以先到「钱包」页充值，或稍后再试。'
    return
  }
  if (status >= 500) {
    payError.value = '支付服务暂时不可用（服务器错误），请稍后再试；已付款的话到「钱包」页看订单。'
    return
  }
  if (!err?.response) {
    payError.value = '网络异常，没连上服务器，请检查网络后重试'
    return
  }
  payError.value = text || '下单失败，请稍后重试'
}

const drawQr = async (text) => {
  if (!text) {
    qrImage.value = ''
    return
  }
  try {
    qrImage.value = await QRCode.toDataURL(text, { width: 240, margin: 1 })
  } catch (e) {
    qrImage.value = ''
  }
}

const syncAfterPay = async () => {
  await loadAccountQuota()
  try {
    const { data } = await billingApi.wallet()
    if (data) wallet.value = data
  } catch (e) {
    /* 余额刷新失败不影响「额度已到账」这个结论 */
  }
}

const startPolling = (orderId) => {
  if (!orderId) {
    // 没有订单号就没法轮询：扫码画面留着，用户自己去钱包看
    payTimeout.value = true
    return
  }
  stopPolling()
  polling.value = true
  payTimeout.value = false
  pollStartedAt = Date.now()
  pollTimer = setInterval(async () => {
    if (Date.now() - pollStartedAt > POLL_MAX_MS) {
      stopPolling()
      payTimeout.value = true
      return
    }
    try {
      const { data } = await billingApi.order(orderId)
      const st = data?.status
      if (!st || st === 'pending') return
      stopPolling()
      if (st === 'fulfilled' || st === 'paid') {
        paidJustNow.value = true
        message.success('支付成功，额度已到账')
        await syncAfterPay()
        window.setTimeout(() => closePay(), 1200)
        return
      }
      // 已取消 / 已退款等：不再等，交给用户去钱包页处理
      payInfo.value = {
        ...payInfo.value,
        status: st,
        message: `订单状态：${statusLabel(st)}，可到「钱包」页继续查看。`,
      }
      payStage.value = 'manual'
    } catch (e) {
      /* 轮询失败不打断，下一次再试 */
    }
  }, POLL_INTERVAL_MS)
}

const reopenPayUrl = () => {
  const url = payInfo.value?.pay_url
  if (!url) {
    message.info('没有可打开的支付链接，请到「钱包」页继续支付')
    return
  }
  window.open(url, '_blank', 'noopener')
}

const applyCheckout = async (data) => {
  payInfo.value = data || {}
  const mode = data?.mode
  if (mode === 'balance') {
    message.success(data?.message || '已用余额支付，额度已到账')
    closePay()
    await syncAfterPay()
    return
  }
  if (mode === 'qrcode' && data?.qr_text) {
    payStage.value = 'qrcode'
    paidJustNow.value = false
    payTimeout.value = false
    await drawQr(data.qr_text)
    startPolling(data.order_id)
    return
  }
  if (mode === 'jump' && data?.pay_url) {
    payStage.value = 'jump'
    paidJustNow.value = false
    payTimeout.value = false
    window.open(data.pay_url, '_blank', 'noopener')
    startPolling(data.order_id)
    return
  }
  // manual（含 qrcode 但没给 qr_text 的兜底）：订单已建，等人工确认
  payStage.value = 'manual'
}

const submitPay = async () => {
  const t = payTarget.value
  if (!t) return
  if (payChannel.value === 'balance' && !balanceEnough.value) {
    shortage.value = round2(Math.max(0, payPrice.value - walletBalance.value))
    return
  }
  placing.value = true
  payError.value = ''
  shortage.value = 0
  try {
    const payload = { kind: t.kind, target_id: t.target_id, channel: payChannel.value }
    // 账户共享包不带 bot_id；机器人专属包必须带
    if (t.bot_id) payload.bot_id = t.bot_id
    const { data } = await billingApi.checkout(payload)
    await applyCheckout(data)
  } catch (err) {
    applyCheckoutError(err)
  } finally {
    placing.value = false
  }
}

onMounted(load)
onBeforeUnmount(stopPolling)
</script>

<style scoped>
/* ---------------- 账户共享额度条 ---------------- */
.quota-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding: 16px 20px;
  margin-bottom: 20px;
  border-radius: var(--brand-radius-card);
  border: 1px solid var(--brand-border);
  background: linear-gradient(120deg, var(--brand-blue-soft) 0%, var(--brand-surface) 62%);
}
.quota-main {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
  min-width: 0;
}
.quota-label {
  font-size: 13px;
  color: var(--brand-text-secondary);
}
.quota-value {
  font-size: 26px;
  font-weight: 800;
  letter-spacing: -0.03em;
  color: var(--brand-blue);
  font-variant-numeric: tabular-nums;
}
.quota-sub {
  font-size: 12px;
  color: var(--brand-text-tertiary);
}
.quota-side {
  font-size: 12px;
  color: var(--brand-text-tertiary);
  font-variant-numeric: tabular-nums;
}

.section-order {
  margin: -6px 0 16px;
  font-size: 12.5px;
  color: var(--brand-text-secondary);
}
.section-order::before {
  content: '';
  display: inline-block;
  width: 6px;
  height: 6px;
  margin-right: 7px;
  border-radius: 50%;
  background: var(--brand-lime);
  vertical-align: middle;
}
.section {
  font-size: 16px;
  font-weight: 600;
  margin: 4px 0 6px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.section-tag {
  font-size: 11px;
  line-height: 18px;
  font-weight: 600;
}
.section-note {
  margin: 0 0 12px;
  font-size: 12.5px;
  color: var(--brand-text-tertiary);
}
.section + .section-note + .ant-row {
  margin-bottom: 28px;
}
.pkg-name {
  font-weight: 600;
  font-size: 14px;
}
.pkg-price {
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.02em;
  margin: 6px 0 4px;
  color: var(--brand-blue);
  font-variant-numeric: tabular-nums;
}
.pkg-meta {
  font-size: 12.5px;
  color: var(--brand-text-secondary);
}
/* 额度有效期：额度包一律不过期，和额度数字分行写清楚 */
.pkg-validity {
  margin-top: 3px;
  color: var(--brand-text-tertiary);
}
/* 「买了就能发」：正向承诺，用绿色而不是告警色 */
.pkg-can-send {
  margin-top: 3px;
  color: #0b8f63;
}
/* 账户共享包：浅蓝边强调「通用」这一档。
   色板里没有 200 档蓝（--brand-blue-soft #e8f0ff 当边线太浅、看不见），所以这里用硬编码。 */
.pkg-shared {
  border-color: #cfe0ff !important;
}
.current {
  border-color: #30d158 !important;
}
.muted {
  color: var(--brand-text-tertiary);
  font-size: 12px;
}

/* ---------------- 直付弹窗 ---------------- */
.pay-head {
  text-align: center;
  margin-bottom: 14px;
}
.pay-amount {
  font-size: 30px;
  font-weight: 900;
  letter-spacing: -0.03em;
  color: var(--brand-text);
  font-variant-numeric: tabular-nums;
}
.pay-target {
  margin-top: 4px;
  font-size: 12.5px;
  color: var(--brand-text-secondary);
}
.pay-channel {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin-top: 6px;
}

.channels {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 8px;
}
.channel {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 10px 8px;
  border-radius: 12px;
  border: 1px solid var(--brand-border);
  background: var(--brand-surface);
  cursor: pointer;
  transition: border-color 0.2s, box-shadow 0.2s;
}
.channel:hover:not(:disabled) {
  border-color: #c9d4e6;
}
.channel.active {
  border-color: var(--brand-blue);
  box-shadow: 0 0 0 3px rgba(20, 107, 255, 0.14);
}
/* 余额不够：整块置灰，别让人点了再被拒 */
.channel.off {
  cursor: not-allowed;
  opacity: 0.5;
}
.channel:disabled {
  cursor: not-allowed;
}
.channel-icon {
  font-size: 17px;
}
.channel-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--brand-text);
}
.channel-check {
  color: var(--brand-blue);
  font-weight: 800;
}

.balance-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 12px;
  padding: 9px 12px;
  border-radius: 10px;
  background: var(--brand-cloud);
  font-size: 12.5px;
  color: var(--brand-text-secondary);
  font-variant-numeric: tabular-nums;
}
.balance-line.short {
  background: #fff7e6;
  color: #a5650a;
}
.balance-link {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--brand-blue);
  white-space: nowrap;
}
.balance-ok {
  color: #0b8f63;
  font-weight: 600;
  white-space: nowrap;
}

.pay-alert {
  margin-top: 12px;
  border-radius: 12px;
}
.pay-btn {
  margin-top: 14px;
  height: 46px;
  font-size: 15px;
}
.pay-hint {
  margin-top: 10px;
  font-size: 11.5px;
  color: var(--brand-text-tertiary);
  line-height: 1.7;
  text-align: center;
}

.qr-box {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 250px;
  border-radius: 16px;
  background: var(--brand-cloud);
  padding: 12px;
}
.qr-img {
  width: 240px;
  height: 240px;
  border-radius: 10px;
  background: #fff;
}
.qr-tip {
  margin: 10px 0 0;
  text-align: center;
  font-size: 12.5px;
  color: var(--brand-text-secondary);
}
.state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin: 12px 0;
  min-height: 20px;
}
.state .ok {
  color: #10b981;
  font-weight: 700;
}
.close-btn {
  margin-top: 4px;
}
</style>

