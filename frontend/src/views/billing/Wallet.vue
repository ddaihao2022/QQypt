<template>
  <div>
    <PageHeader title="钱包" subtitle="余额、充值、卡密兑换与资金流水">
      <template #extra>
        <a-button :loading="loading" @click="loadAll">刷新</a-button>
      </template>
    </PageHeader>

    <a-alert
      class="plan-tip"
      type="info"
      show-icon
      :message="`当前套餐：${planName} · 本月已发 ${planSent} 条`"
    >
      <template #action>
        <a-button type="link" size="small" @click="goPlans">
          套餐与续费 →
        </a-button>
      </template>
    </a-alert>

    <a-row :gutter="[16, 16]">
      <a-col :xs="24" :lg="8">
        <a-card size="small" class="balance-card">
          <div class="label">可用余额</div>
          <div class="amount">¥ {{ (wallet.balance || 0).toFixed(2) }}</div>
          <div class="meta">
            {{ wallet.role === 'agent' ? '代理账号' : '普通账号' }}
            <span v-if="wallet.agent_level_id"> · 等级 {{ wallet.agent_level_id }}</span>
          </div>
          <div class="quota-line">
            账户共享额度
            <b>{{ accountQuotaBalance.toLocaleString() }}</b> 条
            <span class="quota-hint">{{ accountQuotaHint }}</span>
          </div>
        </a-card>
      </a-col>

      <a-col :xs="24" :lg="8">
        <a-card size="small" title="充值">
          <div class="recharge">
            <div class="field-label">充值金额</div>
            <a-input-number
              v-model:value="rechargeAmount"
              :min="1"
              :max="100000"
              :precision="2"
              size="large"
              style="width: 100%"
              addon-before="¥"
            />
            <a-space wrap class="quick">
              <a-button
                v-for="v in quickAmounts"
                :key="v"
                size="small"
                :type="rechargeAmount === v ? 'primary' : 'default'"
                @click="rechargeAmount = v"
              >
                {{ v }}
              </a-button>
            </a-space>

            <div class="field-label" style="margin-top: 14px">支付方式</div>
            <div class="channels">
              <button
                v-for="item in channelOptions"
                :key="item.value"
                class="channel"
                :class="{ active: channel === item.value }"
                type="button"
                @click="channel = item.value"
              >
                <component :is="item.icon" class="channel-icon" :style="{ color: item.color }" />
                <span class="channel-name">{{ item.label }}</span>
                <span v-if="channel === item.value" class="channel-check">✓</span>
              </button>
            </div>

            <a-button
              type="primary"
              size="large"
              block
              class="pay-btn"
              :loading="paying"
              @click="startRecharge"
            >
              支付 ¥ {{ Number(rechargeAmount || 0).toFixed(2) }}
            </a-button>
            <p class="hint">扫码即付，付完自动到账，无需等待人工确认。</p>
          </div>
        </a-card>
      </a-col>

      <a-col :xs="24" :lg="8">
        <a-card size="small" title="卡密兑换">
          <a-form layout="vertical">
            <a-form-item label="卡密">
              <a-input v-model:value="cardCode" placeholder="粘贴卡密后点兑换" />
            </a-form-item>
            <a-button block :loading="redeeming" @click="redeem">兑换</a-button>
          </a-form>
          <p class="hint">兑换后立刻入账，同一张卡只能用一次。</p>
        </a-card>
      </a-col>
    </a-row>

    <a-card size="small" title="我的订单" style="margin-top: 16px">
      <a-table
        :columns="orderColumns"
        :data-source="orders"
        row-key="id"
        size="small"
        :scroll="{ x: 720 }"
        :pagination="false"
        :locale="{ emptyText: '还没有订单' }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'amount'">
            ¥ {{ (record.final_amount || 0).toFixed(2) }}
          </template>
          <template v-else-if="column.key === 'channel'">
            <a-tag v-if="record.channel">{{ channelLabel(record.channel) }}</a-tag>
            <span v-else class="muted">-</span>
          </template>
          <template v-else-if="column.key === 'status'">
            <a-tag :color="orderColor(record.status)">{{ orderLabel(record.status) }}</a-tag>
          </template>
          <template v-else-if="column.key === 'action'">
            <a-space>
              <a v-if="record.status === 'pending'" @click="resume(record)">继续支付</a>
              <span v-else-if="record.note" class="muted">{{ record.note }}</span>
              <span v-else class="muted">-</span>
            </a-space>
          </template>
          <template v-else-if="column.key === 'time'">
            {{ formatTime(record.created_at) }}
          </template>
        </template>
      </a-table>
    </a-card>

    <a-card size="small" title="资金流水" style="margin-top: 16px">
      <a-table
        :columns="ledgerColumns"
        :data-source="ledger"
        row-key="id"
        size="small"
        :scroll="{ x: 640 }"
        :pagination="{ pageSize: 10 }"
        :locale="{ emptyText: '还没有流水' }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'amount'">
            <span :class="record.amount >= 0 ? 'plus' : 'minus'">
              {{ record.amount >= 0 ? '+' : '' }}{{ record.amount.toFixed(2) }}
            </span>
          </template>
          <template v-else-if="column.key === 'kind'">
            <a-tag>{{ ledgerLabel(record.kind) }}</a-tag>
          </template>
          <template v-else-if="column.key === 'balance'">
            {{ (record.balance_after || 0).toFixed(2) }}
          </template>
          <template v-else-if="column.key === 'time'">
            {{ formatTime(record.created_at) }}
          </template>
        </template>
      </a-table>
    </a-card>

    <!-- 站内支付：二维码/跳转 + 自动轮询到账 -->
    <a-modal
      v-model:open="payOpen"
      :width="420"
      :footer="null"
      :mask-closable="false"
      class="pay-modal"
      @cancel="closePay"
    >
      <div class="pay-head">
        <div class="pay-amount">¥ {{ Number(payInfo.amount || 0).toFixed(2) }}</div>
        <div class="pay-channel">
          <a-tag :color="payInfo.channel === 'wxpay' ? 'green' : 'blue'">
            {{ channelLabel(payInfo.channel) }}
          </a-tag>
          <span class="muted">订单 {{ payInfo.order_no }}</span>
        </div>
      </div>

      <div class="qr-box">
        <img v-if="qrImage" :src="qrImage" alt="支付二维码" class="qr-img" />
        <a-spin v-else-if="payInfo.mode === 'qrcode'" size="large" />
        <div v-else class="jump-box">
          <p class="jump-hint">{{ payInfo.message || '请在打开的页面完成支付' }}</p>
          <a-button type="primary" :href="payInfo.pay_url" target="_blank" rel="noopener">
            打开支付页面
          </a-button>
        </div>
      </div>

      <p v-if="payInfo.mode === 'qrcode'" class="qr-tip">
        请用{{ channelLabel(payInfo.channel) }}扫一扫，付款后自动到账
      </p>
      <div class="state">
        <a-spin v-if="polling" size="small" />
        <span :class="paidJustNow ? 'ok' : 'muted'">
          {{ paidJustNow ? '支付成功，余额已到账' : '等待支付结果…' }}
        </span>
      </div>
      <a-button block class="close-btn" @click="closePay">稍后支付</a-button>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { formatDate, formatServerTime } from '@/utils/time'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { AlipayCircleOutlined, WechatOutlined } from '@ant-design/icons-vue'
import QRCode from 'qrcode'
import PageHeader from '@/components/PageHeader.vue'
import { billingApi } from '@/api/billing'
import { detailText } from '@/api/index'

const loading = ref(false)
const redeeming = ref(false)
const paying = ref(false)

const wallet = ref({ balance: 0, role: 'user', agent_level_id: null })
// 账户共享额度：优先用 /billing/wallet 里的 account_quota，缺失时退回 /billing/quota
const accountQuota = ref({
  balance: 0,
  total_granted: 0,
  total_used: 0,
  expires_at: null,
  expired: false,
})
// 余额来源：钱包接口优先（一次拿全），没这个字段时退回 /billing/quota 的结果
const accountQuotaBalance = computed(() => {
  const fromWallet = wallet.value?.account_quota
  if (fromWallet !== undefined && fromWallet !== null) return Number(fromWallet) || 0
  return Number(accountQuota.value?.balance) || 0
})
// 有效期来自同一次 /billing/quota 请求，拿不到就只说「通用」，不新增请求
const accountQuotaHint = computed(() => {
  const base = '名下所有机器人通用'
  const raw = accountQuota.value?.expires_at
  if (!raw) return base
  const day = formatDate(raw)
  if (!day) return base
  return accountQuota.value?.expired ? `${base} · 额度已到期（${day}）` : `${base} · 有效期至 ${day}`
})
const router = useRouter()
const goPlans = () => router.push('/billing/plans')

const planName = ref('免费版')
const planSent = ref(0)
const ledger = ref([])
const orders = ref([])
const rechargeAmount = ref(50)
const channel = ref('alipay')
const cardCode = ref('')
const quickAmounts = [10, 30, 50, 100, 500]

const channelOptions = [
  { value: 'alipay', label: '支付宝', icon: AlipayCircleOutlined, color: '#1677ff' },
  { value: 'wxpay', label: '微信支付', icon: WechatOutlined, color: '#07c160' },
]

// 支付弹窗状态
const payOpen = ref(false)
const payInfo = ref({})
const qrImage = ref('')
const polling = ref(false)
const paidJustNow = ref(false)
let pollTimer = null
let pollStartedAt = 0

const orderColumns = [
  { title: '订单号', dataIndex: 'order_no', key: 'order_no', width: 200 },
  { title: '内容', dataIndex: 'title', key: 'title' },
  { title: '金额', key: 'amount', width: 100 },
  { title: '通道', key: 'channel', width: 100 },
  { title: '状态', key: 'status', width: 110 },
  { title: '操作 / 结果', key: 'action', width: 220 },
  { title: '时间', key: 'time', width: 170 },
]

const ledgerColumns = [
  { title: '时间', key: 'time', width: 170 },
  { title: '类型', key: 'kind', width: 110 },
  { title: '变动', key: 'amount', width: 110 },
  { title: '余额', key: 'balance', width: 110 },
  { title: '说明', dataIndex: 'description', key: 'description' },
]

const orderColor = (s) =>
  ({ pending: 'orange', paid: 'blue', fulfilled: 'green', cancelled: 'default', refunded: 'red' }[s] ||
  'default')
const orderLabel = (s) =>
  ({ pending: '待支付', paid: '已支付', fulfilled: '已完成', cancelled: '已取消', refunded: '已退款' }[s] ||
  s)
const channelLabel = (c) => ({ alipay: '支付宝', wxpay: '微信支付', qqpay: 'QQ 钱包' }[c] || c || '-')
const ledgerLabel = (k) =>
  ({
    recharge: '充值',
    consume: '消费',
    commission: '分成',
    refund: '退款',
    adjust: '调账',
  }[k] || k)

const formatTime = (v) => formatServerTime(v)

const loadAll = async () => {
  loading.value = true
  try {
    const [w, l, o, p, q] = await Promise.all([
      billingApi.wallet(),
      billingApi.ledger({ limit: 50 }),
      billingApi.orders({ limit: 20 }),
      billingApi.plans().catch(() => null),
      // 账户共享额度端点可能还没上线：失败就当 0，不影响钱包主体
      billingApi.accountQuota().catch(() => null),
    ])
    if (p?.data) {
      planName.value = p.data.plan_name || '免费版'
      planSent.value = p.data.sent || 0
    }
    if (q?.data) {
      accountQuota.value = {
        balance: Number(q.data.balance) || 0,
        total_granted: Number(q.data.total_granted) || 0,
        total_used: Number(q.data.total_used) || 0,
        expires_at: q.data.expires_at || null,
        expired: q.data.expired === true,
      }
    }
    wallet.value = w.data || wallet.value
    ledger.value = l.data || []
    orders.value = o.data || []
  } catch (e) {
    /* 错误提示由拦截器统一给出 */
  } finally {
    loading.value = false
  }
}

const stopPolling = () => {
  polling.value = false
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

const closePay = () => {
  stopPolling()
  qrImage.value = ''
  payInfo.value = {}
  paidJustNow.value = false
  payOpen.value = false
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

const startPolling = (orderId) => {
  stopPolling()
  polling.value = true
  pollStartedAt = Date.now()
  pollTimer = setInterval(async () => {
    // 5 分钟没付就停，避免无意义的请求
    if (Date.now() - pollStartedAt > 5 * 60 * 1000) {
      stopPolling()
      message.info('二维码已超时，请重新发起支付')
      return
    }
    try {
      const { data } = await billingApi.order(orderId)
      if (data?.status && data.status !== 'pending') {
        stopPolling()
        if (data.status === 'fulfilled' || data.status === 'paid') {
          paidJustNow.value = true
          message.success('支付成功，余额已到账')
          await loadAll()
          window.setTimeout(() => closePay(), 1200)
        } else {
          message.warning(`订单状态：${orderLabel(data.status)}`)
        }
      }
    } catch (e) {
      /* 轮询失败不打断，下一次再试 */
    }
  }, 2000)
}

const openPayment = async (data) => {
  payInfo.value = data
  payOpen.value = true
  paidJustNow.value = false
  await drawQr(data.qr_text)
  if (data.order?.id) startPolling(data.order.id)
}

const startRecharge = async () => {
  const amount = Number(rechargeAmount.value || 0)
  if (!amount || amount <= 0) {
    message.warning('请填充值金额')
    return
  }
  paying.value = true
  try {
    const { data } = await billingApi.recharge({ amount, channel: channel.value })
    if (data?.mode === 'free' || data?.mode === 'manual') {
      message.success(data?.message || '已到账')
      await loadAll()
      return
    }
    await openPayment(data)
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '发起支付失败，请稍后重试')
  } finally {
    paying.value = false
  }
}

const resume = async (record) => {
  paying.value = true
  try {
    const { data } = await billingApi.payIntent(record.id, {
      provider: 'yipay',
      channel: record.channel || channel.value,
    })
    if (data?.mode === 'free') {
      message.success(data?.message || '已到账')
      await loadAll()
      return
    }
    await openPayment(data)
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '获取支付信息失败')
  } finally {
    paying.value = false
  }
}

const redeem = async () => {
  if (!cardCode.value.trim()) {
    message.warning('请填卡密')
    return
  }
  redeeming.value = true
  try {
    const res = await billingApi.redeem(cardCode.value.trim())
    message.success(res.data?.message || '兑换成功')
    cardCode.value = ''
    await loadAll()
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    redeeming.value = false
  }
}

watch(channel, () => {
  // 换通道后二维码得重新生成，这里只在没有进行中的支付时清空预览
  if (!payOpen.value) qrImage.value = ''
})

onMounted(loadAll)
onBeforeUnmount(stopPolling)
</script>

<style scoped>
.plan-tip {
  margin-bottom: 16px;
  border-radius: 14px;
}

.balance-card {
  background: linear-gradient(150deg, #0b5cff, #0038b8);
  border: none !important;
  color: #fff;
}
.balance-card :deep(.ant-card-body) {
  padding: 22px;
}
.label {
  font-size: 12.5px;
  opacity: 0.82;
}
.amount {
  font-size: 30px;
  font-weight: 700;
  letter-spacing: -0.02em;
  margin: 6px 0 4px;
  font-variant-numeric: tabular-nums;
}
.meta {
  font-size: 12px;
  opacity: 0.78;
}
/* 账户共享额度：钱包卡里的一条补充信息，不抢余额的视觉重心 */
.quota-line {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid rgba(255, 255, 255, 0.22);
  font-size: 12.5px;
  opacity: 0.92;
}
.quota-line b {
  margin: 0 2px;
  font-size: 16px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}
.quota-hint {
  margin-left: 6px;
  font-size: 11.5px;
  opacity: 0.72;
}

.recharge .field-label {
  font-size: 12.5px;
  color: var(--brand-text-secondary);
  margin-bottom: 6px;
}
.quick {
  margin-top: 8px;
}

.channels {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.channel {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--brand-border);
  background: #fff;
  cursor: pointer;
  transition: border-color 0.2s, box-shadow 0.2s;
}
.channel:hover {
  border-color: #c9d4e6;
}
.channel.active {
  border-color: var(--brand-blue);
  box-shadow: 0 0 0 3px rgba(20, 107, 255, 0.14);
}
.channel-icon {
  font-size: 18px;
}
.channel-name {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--brand-text);
}
.channel-check {
  margin-left: auto;
  color: var(--brand-blue);
  font-weight: 800;
}

.pay-btn {
  margin-top: 16px;
  height: 46px;
  font-size: 15px;
}

.hint {
  margin-top: 10px;
  color: var(--brand-text-tertiary);
  font-size: 12px;
  line-height: 1.7;
}
.muted {
  color: var(--brand-text-tertiary);
  font-size: 12px;
}
.plus {
  color: #10b981;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.minus {
  color: #ef4444;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

/* ---------------- 支付弹窗 ---------------- */
.pay-head {
  text-align: center;
  margin-bottom: 14px;
}
.pay-amount {
  font-size: 30px;
  font-weight: 900;
  letter-spacing: -0.03em;
  color: var(--brand-text);
}
.pay-channel {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin-top: 6px;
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
.jump-box {
  text-align: center;
}
.jump-hint {
  margin-bottom: 12px;
  color: var(--brand-text-secondary);
  font-size: 13px;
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
