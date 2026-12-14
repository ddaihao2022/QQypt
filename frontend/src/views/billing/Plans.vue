<template>
  <div class="plans-page">
    <PageHeader
      title="套餐与续费"
      subtitle="按「发送条数」计费：收到多少条都不算钱，套餐到期或用完再续即可"
    >
      <template #extra>
        <a-button :loading="loading" @click="load">刷新</a-button>
        <a-button @click="go('/billing')">去充值余额</a-button>
      </template>
    </PageHeader>

    <a-spin :spinning="loading">
      <!-- 当前状态 -->
      <section class="current">
        <div class="current-main">
          <div class="current-label">当前套餐</div>
          <div class="current-name">
            {{ data.plan_name }}
            <a-tag v-if="data.current_plan_code === 'free'" color="default">免费</a-tag>
            <a-tag v-else color="blue">已订阅</a-tag>
          </div>
          <div class="current-meta">
            <span v-if="data.expires_at">
              有效期至 {{ formatDate(data.expires_at) }}
              <a-tag :color="daysLeft <= 7 ? 'orange' : 'green'">
                剩 {{ daysLeft }} 天
              </a-tag>
            </span>
            <span v-else>免费版长期有效，随时可以升级</span>
          </div>
        </div>
        <div class="current-usage">
          <div class="usage-head">
            <span>本周期发送</span>
            <span class="usage-num">
              {{ num(data.sent) }}
              <i>/ {{ data.allowance > 0 ? num(data.allowance) : '不限' }}</i>
            </span>
          </div>
          <div v-if="periodRange" class="usage-period">周期区间 {{ periodRange }}</div>
          <div class="usage-bar">
            <span :style="{ width: percent + '%' }" :class="{ hot: percent >= 80 }" />
          </div>
          <div class="usage-foot">
            <span>收到 {{ num(data.received) }} 条（不计费）</span>
            <span v-if="data.remaining !== null">剩余 {{ num(data.remaining) }} 条</span>
          </div>
          <!-- 套餐额度用尽后由已购买的额度顶上：只计量不拦，所以 sent 可能大于 allowance -->
          <div v-if="overCount > 0" class="usage-over">
            已用额度包 {{ num(overCount) }} 条（套餐额度用尽后自动使用已购买的额度继续发送）
          </div>
        </div>
      </section>

      <!-- 周期切换 -->
      <div class="cycle">
        <a-radio-group v-model:value="period" button-style="solid">
          <a-radio-button value="month">月付</a-radio-button>
          <a-radio-button value="year">年付 · 省 2 个月</a-radio-button>
        </a-radio-group>
        <span class="cycle-hint">年付一次买 12 个月，价格等于 10 个月</span>
      </div>

      <!-- 套餐卡片 -->
      <div class="plan-grid">
        <article
          v-for="plan in data.plans"
          :key="plan.id"
          class="plan"
          :class="{ 'plan--hot': plan.highlight, 'plan--current': plan.current }"
        >
          <div v-if="plan.highlight" class="plan-flag">推荐</div>
          <div class="plan-head">
            <div class="plan-name">{{ plan.name }}</div>
            <div class="plan-tagline">{{ plan.tagline }}</div>
          </div>
          <div class="plan-price">
            <span class="cur">¥</span>
            <span class="num">{{ priceOf(plan) }}</span>
            <span class="unit">/ {{ period === 'year' ? '年' : '月' }}</span>
          </div>
          <div class="plan-quota">
            每周期发送 <strong>{{ plan.monthly_sent_quota ? num(plan.monthly_sent_quota) : '不限' }}</strong> 条
          </div>
          <ul class="plan-features">
            <li v-for="(item, idx) in plan.features" :key="idx">
              <CheckOutlined /> {{ item }}
            </li>
          </ul>
          <a-button
            class="plan-cta"
            :type="plan.current ? 'default' : plan.highlight ? 'primary' : 'default'"
            :block="true"
            :loading="buyingId === plan.id"
            :disabled="plan.current && data.expires_at && period === 'month' && Number(priceOf(plan)) === 0"
            @click="buy(plan)"
          >
            {{ ctaOf(plan) }}
          </a-button>
          <!-- 余额支付：有钱就直接扣，不用扫码；不够就把差额写在按钮上 -->
          <a-button
            v-if="Number(priceOf(plan)) > 0"
            class="plan-balance"
            type="link"
            size="small"
            block
            :loading="buyingId === plan.id"
            :disabled="balance < Number(priceOf(plan))"
            @click="buy(plan, true)"
          >
            <template v-if="balance >= Number(priceOf(plan))">
              用余额支付（余额 ¥{{ balance.toFixed(2) }}）
            </template>
            <template v-else>
              余额 ¥{{ balance.toFixed(2) }}，还差 ¥{{
                (Number(priceOf(plan)) - balance).toFixed(2)
              }}
            </template>
          </a-button>
        </article>
      </div>

      <a-alert
        type="info"
        show-icon
        class="note"
        message="计费口径"
        :description="billingNote"
      />
    </a-spin>

    <!-- 支付弹窗 -->
    <a-modal
      v-model:open="payOpen"
      :width="420"
      :footer="null"
      :mask-closable="false"
      @cancel="closePay"
    >
      <div class="pay-head">
        <div class="pay-title">{{ payInfo.title }}</div>
        <div class="pay-amount">¥ {{ Number(payInfo.amount || 0).toFixed(2) }}</div>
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
        请用{{ channelLabel(payInfo.channel) }}扫一扫，付完自动开通
      </p>
      <div class="pay-state">
        <a-spin v-if="polling" size="small" />
        <span :class="paidJustNow ? 'ok' : 'muted'">
          {{ paidJustNow ? '支付成功，套餐已开通' : '等待支付结果…' }}
        </span>
      </div>
      <a-button block @click="closePay">稍后支付</a-button>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { parseServerTime } from '@/utils/time'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { CheckOutlined } from '@ant-design/icons-vue'
import QRCode from 'qrcode'
import PageHeader from '@/components/PageHeader.vue'
import { billingApi } from '@/api/billing'
import { detailText } from '@/api/index'

const router = useRouter()
const loading = ref(false)
const buyingId = ref(null)
const period = ref('month')

const data = ref({
  plans: [],
  current_plan_code: 'free',
  plan_name: '免费版',
  expires_at: null,
  // 计费周期口径：订阅用户按订阅日滚动，免费版按自然月。
  // 老接口没有 period_* 时按自然月降级；month 现在是「周期键」（S261213 / 2026-12），不是日期。
  period_kind: 'calendar',
  period_start: null,
  period_end: null,
  period_label: '',
  // 套餐额度用尽、由已购买额度顶上的条数（老接口没有就按 0）
  over: 0,
  sent: 0,
  received: 0,
  allowance: 0,
  remaining: null,
})

const payOpen = ref(false)
const payInfo = ref({})
const qrImage = ref('')
const polling = ref(false)
const paidJustNow = ref(false)
//: 钱包余额：够就直接用余额付，不够在卡片上写清差多少
const balance = ref(0)
let pollTimer = null
let orderId = null

const go = (to) => router.push(to)
const num = (v) => Number(v || 0).toLocaleString('zh-CN')

const percent = computed(() => {
  if (!data.value.allowance) return 0
  return Math.min(100, Math.round((data.value.sent / data.value.allowance) * 100))
})

// 超出套餐额度、由已购买额度继续发送的条数；缺字段/负数一律当 0
const overCount = computed(() => {
  const n = Number(data.value.over)
  return Number.isFinite(n) && n > 0 ? n : 0
})

// 周期口径：后端给了 subscription 才算订阅周期，其余（含老接口无字段）按自然月
const periodKind = computed(() =>
  data.value.period_kind === 'subscription' ? 'subscription' : 'calendar'
)

// 周期区间由后端直接给（"2026-12-13 ~ 2027-01-11"），空就不显示
const periodRange = computed(() => String(data.value.period_label || '').trim())

// 「12月13日」从 period_label 的起点取，和上面显示的区间同源，不会出现差一天
const periodStartLabel = computed(() => {
  const first = periodRange.value.split('~')[0].trim()
  const m = first.match(/^(\d{4})-(\d{2})-(\d{2})$/)
  if (!m) return ''
  return `${Number(m[2])}月${Number(m[3])}日`
})

const billingNote = computed(() => {
  const head = '只统计「机器人发出的消息」，收到的消息、被拦截的消息都不扣额度。'
  // 这句是本轮的核心承诺：月额度用尽 ≠ 停发，买过的额度包还能顶
  const pkg = '套餐额度用尽后，购买的额度包仍可继续发送。'
  const tail = '套餐可提前续费，剩余天数累加。'
  if (periodKind.value === 'subscription') {
    const start = periodStartLabel.value
    const cycle = start
      ? `额度按订阅周期重置（订阅日 ${start} 起每 30 天一个周期）；没订阅时按自然月。`
      : '额度按订阅周期重置；没订阅时按自然月。'
    return head + cycle + pkg + tail
  }
  return `${head}额度按自然月 1 日重置。${pkg}${tail}`
})

const daysLeft = computed(() => {
  if (!data.value.expires_at) return 0
  const end = parseServerTime(data.value.expires_at).getTime()
  return Math.max(0, Math.ceil((end - Date.now()) / 86400000))
})

const formatDate = (v) =>
  v ? parseServerTime(v).toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }) : '-'

const priceOf = (plan) =>
  Number(period.value === 'year' ? plan.price_year : plan.price_month || 0).toFixed(
    Number(period.value === 'year' ? plan.price_year : plan.price_month) % 1 === 0 ? 0 : 2
  )

const ctaOf = (plan) => {
  if (Number(period.value === 'year' ? plan.price_year : plan.price_month) === 0) {
    return plan.current ? '当前套餐' : '使用免费版'
  }
  if (plan.current) return '续费'
  return data.value.current_plan_code === 'free' ? '立即开通' : '升级到这个套餐'
}

const load = async () => {
  loading.value = true
  try {
    const { data: res } = await billingApi.plans()
    if (res) data.value = res
    // 余额支付要用：够不够直接在卡片上写清楚，省得点进去才发现差几块
    try {
      const wallet = await billingApi.wallet()
      balance.value = Number(wallet.data?.balance || 0)
    } catch (e) {
      balance.value = 0
    }
  } catch (e) {
    /* 拦截器统一提示 */
  } finally {
    loading.value = false
  }
}

const channelLabel = (c) => ({ alipay: '支付宝', wxpay: '微信支付', qqpay: 'QQ 钱包' }[c] || '支付宝')

const stopPolling = () => {
  polling.value = false
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

const closePay = () => {
  stopPolling()
  payOpen.value = false
  qrImage.value = ''
  payInfo.value = {}
  paidJustNow.value = false
  orderId = null
}

const startPolling = () => {
  stopPolling()
  polling.value = true
  const startedAt = Date.now()
  pollTimer = setInterval(async () => {
    if (Date.now() - startedAt > 5 * 60 * 1000) {
      stopPolling()
      return
    }
    try {
      const { data: order } = await billingApi.order(orderId)
      if (order?.status && order.status !== 'pending') {
        stopPolling()
        if (order.status === 'fulfilled' || order.status === 'paid') {
          paidJustNow.value = true
          message.success('开通成功，额度已生效')
          await load()
          window.setTimeout(() => closePay(), 1200)
        }
      }
    } catch (e) {
      /* 轮询失败就等下一次 */
    }
  }, 2000)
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

const buy = async (plan, useBalance = false) => {
  const price = Number(period.value === 'year' ? plan.price_year : plan.price_month)
  buyingId.value = plan.id
  try {
    const { data: res } = await billingApi.subscribe(plan.id, {
      period: period.value,
      channel: 'alipay',
      pay_with_balance: useBalance,
    })
    if (res?.mode === 'free') {
      message.success(res.message || '已开通')
      await load()
      return
    }
    // 余额支付：后端已经扣钱 + 开通，不弹二维码
    if (res?.mode === 'balance') {
      message.success(res.message || '已用余额支付并开通')
      await load()
      return
    }
    payInfo.value = {
      title: `${plan.name}（${period.value === 'year' ? '年付' : '月付'}）`,
      amount: price,
      mode: res.mode,
      qr_text: res.qr_text,
      pay_url: res.pay_url,
      channel: res.channel,
    }
    orderId = res.order?.id
    payOpen.value = true
    await drawQr(res.qr_text)
    if (orderId) startPolling()
  } catch (error) {
    message.error(detailText(error?.response?.data?.detail) || '发起支付失败')
  } finally {
    buyingId.value = null
  }
}

onMounted(load)
onBeforeUnmount(stopPolling)
</script>

<style scoped>
.plans-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* 当前套餐 */
.current {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  padding: 20px 24px;
  border-radius: 18px;
  background: linear-gradient(120deg, #0b3fd6 0%, #146bff 55%, #2f8bff 100%);
  color: #fff;
  flex-wrap: wrap;
}
.current-label {
  font-size: 12px;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  opacity: 0.78;
}
.current-name {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 6px 0 4px;
  font-size: 24px;
  font-weight: 800;
  letter-spacing: -0.02em;
}
.current-meta {
  font-size: 12.5px;
  opacity: 0.9;
}
.current-usage {
  flex: 0 1 380px;
  min-width: 260px;
}
.usage-head {
  display: flex;
  justify-content: space-between;
  font-size: 12.5px;
  opacity: 0.9;
}
.usage-num {
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}
.usage-num i {
  font-style: normal;
  font-weight: 500;
  opacity: 0.75;
}
.usage-period {
  margin-top: 5px;
  font-size: 11.5px;
  opacity: 0.78;
  font-variant-numeric: tabular-nums;
}
/* 额度包顶上的条数：正面信息，不用告警色（蓝底卡片上用浅绿） */
.usage-over {
  display: inline-flex;
  align-items: center;
  margin-top: 8px;
  padding: 3px 10px;
  border-radius: 999px;
  background: rgba(201, 255, 61, 0.16);
  border: 1px solid rgba(201, 255, 61, 0.34);
  color: #eaffb0;
  font-size: 11.5px;
  line-height: 1.5;
}
.usage-bar {
  margin: 8px 0 6px;
  height: 8px;
  border-radius: 99px;
  background: rgba(255, 255, 255, 0.24);
  overflow: hidden;
}
.usage-bar span {
  display: block;
  height: 100%;
  border-radius: 99px;
  background: var(--brand-lime);
  transition: width 0.3s ease;
}
.usage-bar span.hot {
  background: #ffd166;
}
.usage-foot {
  display: flex;
  justify-content: space-between;
  font-size: 11.5px;
  opacity: 0.82;
}

.cycle {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.cycle-hint {
  font-size: 12.5px;
  color: var(--brand-text-tertiary);
}

/* 套餐卡 */
.plan-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}
.plan {
  position: relative;
  display: flex;
  flex-direction: column;
  padding: 20px;
  border-radius: 16px;
  border: 1px solid var(--brand-border);
  background: var(--brand-surface);
  transition: transform 0.18s ease, box-shadow 0.18s ease, border-color 0.18s ease;
}
.plan:hover {
  transform: translateY(-2px);
  box-shadow: 0 12px 28px rgba(17, 24, 39, 0.08);
}
.plan--hot {
  border-color: var(--brand-blue);
  box-shadow: 0 0 0 3px rgba(20, 107, 255, 0.12);
}
.plan--current {
  border-color: var(--brand-lime);
  background: linear-gradient(180deg, #f7ffe6 0%, #ffffff 40%);
}
.plan-flag {
  position: absolute;
  top: 12px;
  right: 12px;
  padding: 2px 8px;
  border-radius: 99px;
  background: var(--brand-blue);
  color: #fff;
  font-size: 10.5px;
  font-weight: 700;
}
.plan-name {
  font-size: 16px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: var(--brand-text);
}
.plan-tagline {
  margin-top: 4px;
  font-size: 12px;
  color: var(--brand-text-tertiary);
  min-height: 34px;
}
.plan-price {
  display: flex;
  align-items: baseline;
  gap: 2px;
  margin: 10px 0 4px;
}
.plan-price .cur {
  font-size: 14px;
  font-weight: 700;
  color: var(--brand-text-secondary);
}
.plan-price .num {
  font-size: 32px;
  font-weight: 900;
  letter-spacing: -0.03em;
  color: var(--brand-text);
  font-variant-numeric: tabular-nums;
}
.plan-price .unit {
  font-size: 12px;
  color: var(--brand-text-tertiary);
}
.plan-quota {
  font-size: 12.5px;
  color: var(--brand-text-secondary);
}
.plan-quota strong {
  color: var(--brand-text);
}
.plan-features {
  list-style: none;
  padding: 0;
  margin: 14px 0 18px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: 1;
}
.plan-features li {
  display: flex;
  gap: 6px;
  font-size: 12.5px;
  color: var(--brand-text-secondary);
  line-height: 1.55;
}
.plan-features :deep(.anticon) {
  color: #12b981;
  margin-top: 3px;
  flex: none;
}
.plan-cta {
  height: 40px;
  font-weight: 700;
}

.note {
  border-radius: 14px;
}

/* 支付弹窗 */
.pay-head {
  text-align: center;
  margin-bottom: 14px;
}
.pay-title {
  font-size: 13px;
  color: var(--brand-text-secondary);
}
.pay-amount {
  margin-top: 4px;
  font-size: 28px;
  font-weight: 900;
  letter-spacing: -0.03em;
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
  font-size: 13px;
  color: var(--brand-text-secondary);
}
.qr-tip {
  margin: 10px 0 0;
  text-align: center;
  font-size: 12.5px;
  color: var(--brand-text-secondary);
}
.pay-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin: 12px 0;
  min-height: 20px;
  font-size: 12.5px;
}
.pay-state .ok {
  color: #10b981;
  font-weight: 700;
}
.pay-state .muted {
  color: var(--brand-text-tertiary);
}

@media (max-width: 1200px) {
  .plan-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 768px) {
  .current {
    padding: 16px;
    gap: 14px;
  }
  .current-name {
    font-size: 20px;
  }
  .plan-grid {
    grid-template-columns: 1fr;
    gap: 10px;
  }
  .plan-tagline {
    min-height: 0;
  }
}
</style>
