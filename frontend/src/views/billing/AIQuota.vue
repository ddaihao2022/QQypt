<template>
  <div class="ai-quota">
    <PageHeader
      title="AI 额度"
      subtitle="按 token 消耗的预付额度，和消息条数套餐分开计费；扫码直接付款，不用先充钱包"
    />

    <a-spin :spinning="loading">
      <a-row :gutter="16" class="stat-row">
        <a-col :xs="24" :sm="12" :md="6">
          <a-card :bordered="false" class="stat-card">
            <a-statistic title="当前余额" :value="account.balance" suffix="token" />
          </a-card>
        </a-col>
        <a-col :xs="24" :sm="12" :md="6">
          <a-card :bordered="false" class="stat-card">
            <a-statistic title="本月消耗" :value="account.month_cost" suffix="token" />
          </a-card>
        </a-col>
        <a-col :xs="24" :sm="12" :md="6">
          <a-card :bordered="false" class="stat-card">
            <a-statistic title="本月调用" :value="account.month_calls" suffix="次" />
          </a-card>
        </a-col>
        <a-col :xs="24" :sm="12" :md="6">
          <a-card :bordered="false" class="stat-card">
            <a-statistic title="钱包余额" :value="walletBalance" :precision="2" prefix="¥" />
          </a-card>
        </a-col>
      </a-row>

      <a-card :bordered="false" class="section">
        <template #title>买额度</template>
        <template #extra>
          <a-radio-group v-model:value="channel" size="small" button-style="solid">
            <a-radio-button value="alipay">支付宝</a-radio-button>
            <a-radio-button value="wxpay">微信</a-radio-button>
          </a-radio-group>
        </template>

        <a-row :gutter="16">
          <a-col v-for="pack in packs" :key="pack.id" :xs="24" :sm="12" :md="6">
            <a-card
              :bordered="!pack.highlight"
              :class="['pack-card', pack.highlight && 'pack-highlight']"
            >
              <div class="pack-name">{{ pack.name }}</div>
              <div class="pack-token">{{ formatTokens(pack.tokens) }} token</div>
              <div v-if="pack.bonus" class="pack-bonus">送 {{ formatTokens(pack.bonus) }}</div>
              <div class="pack-price">¥{{ pack.price }}</div>
              <div class="pack-tagline">{{ pack.tagline }}</div>
              <div class="pack-unit">¥{{ pack.price_per_million }} / 百万 token</div>
              <a-button
                type="primary"
                block
                :loading="buyingId === pack.id"
                @click="buy(pack)"
              >
                立即购买
              </a-button>
            </a-card>
          </a-col>
        </a-row>
        <a-empty v-if="!packs.length && !loading" description="平台暂时没有上架额度包" />

        <a-divider orientation="left" class="card-divider">或者用工卡密兑换</a-divider>
        <a-space class="redeem-row">
          <a-input
            v-model:value="cardCode"
            placeholder="输入 AI 额度卡密"
            style="width: 300px"
            allow-clear
            @press-enter="redeem"
          />
          <a-button :loading="redeeming" @click="redeem">兑换</a-button>
          <span class="hint">卡密由管理员发放，兑换后额度立即到账</span>
        </a-space>
      </a-card>

      <a-card :bordered="false" class="section">
        <a-tabs v-model:activeKey="tab">
          <a-tab-pane key="logs" tab="调用明细">
            <a-space class="mb">
              <a-select
                v-model:value="filterBot"
                placeholder="全部机器人"
                style="width: 200px"
                allow-clear
                @change="loadLogs"
              >
                <a-select-option v-for="b in bots" :key="b.id" :value="b.id">
                  {{ b.remark || b.bot_name || b.bot_appid }}
                </a-select-option>
              </a-select>
              <a-button @click="loadLogs">刷新</a-button>
            </a-space>

            <a-table
              :columns="columns"
              :data-source="logs"
              :pagination="false"
              size="small"
              row-key="id"
              :scroll="{ x: 760 }"
            >
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'created_at'">
                  {{ formatTime(record.created_at) }}
                </template>
                <template v-else-if="column.key === 'ok'">
                  <a-tag :color="record.ok ? 'green' : 'red'">
                    {{ record.ok ? '成功' : '失败' }}
                  </a-tag>
                  <span v-if="record.error" class="hint">{{ record.error }}</span>
                </template>
                <template v-else-if="column.key === 'cost'">
                  {{ record.cost_tokens }}
                </template>
              </template>
            </a-table>
            <a-empty v-if="!logs.length && !loading" description="还没有调用记录" />
          </a-tab-pane>

          <a-tab-pane key="about" tab="怎么算钱">
            <div class="about">
              <p>
                <b>只按「折合 token」计费。</b>输入按 1 倍、输出按 3 倍折算：
                <code>消耗 = 输入 token + 输出 token × 3</code>
              </p>
              <p>
                <b>和消息套餐分开。</b>消息套餐按「发出去多少条」算，AI 额度按「模型读了多少字」算，
                两边互不占用。额度用完只会让 AI 停止回复，不影响机器人原有的快捷回复和插件。
              </p>
              <p>
                <b>失败不收费。</b>上游超时、报错、被限流时不会扣额度；只有真正拿到回复才扣。
              </p>
              <p>
                <b>推理过程也计费。</b>模型回答前会先"想一遍"，这段思考的 token 你看不到，
                但按输出价格算在里面，所以偶尔「回答很短却扣得多」是正常的。
              </p>
              <p>
                <b>不过期。</b>买到的额度一直有效，不会月底清零。
              </p>
              <p class="hint">
                付款支持支付宝 / 微信扫码；钱包里有余额的话，也可以在支付弹窗里一键用余额付。
              </p>
            </div>
          </a-tab-pane>
        </a-tabs>
      </a-card>
    </a-spin>

    <!-- 支付弹窗 -->
    <a-modal
      v-model:open="payOpen"
      :footer="null"
      :closable="true"
      :mask-closable="false"
      width="380px"
      centered
      @cancel="closePay"
    >
      <div class="pay-head">
        <div class="pay-title">支付 ¥{{ payInfo.amount }}</div>
        <div class="pay-channel">
          <a-tag :color="payInfo.channel === 'wxpay' ? 'green' : 'blue'">
            {{ channelLabel(payInfo.channel) }}
          </a-tag>
          <span class="muted">订单 {{ payInfo.order_no }}</span>
        </div>
        <div class="pay-tokens">到账 {{ formatTokens(payInfo.tokens) }} token</div>
      </div>

      <div class="qr-box">
        <img v-if="qrImage" :src="qrImage" alt="支付二维码" class="qr-img" />
        <a-spin v-else-if="payInfo.mode === 'qrcode' || payInfo.mode === 'jump'" size="large" />
        <div v-else class="jump-box">
          <p class="jump-hint">{{ payInfo.message || '请在打开的页面完成支付' }}</p>
          <a-button v-if="payInfo.pay_url" type="primary" :href="payInfo.pay_url" target="_blank" rel="noopener">
            打开支付页面
          </a-button>
        </div>
      </div>

      <p v-if="payInfo.qr_text" class="qr-tip">
        请用{{ channelLabel(payInfo.channel) }}扫一扫，付款后额度自动到账
      </p>

      <div class="state">
        <a-spin v-if="polling" size="small" />
        <span :class="paidJustNow ? 'ok' : 'muted'">
          {{ paidJustNow ? '支付成功，额度已到账' : '等待支付结果…' }}
        </span>
      </div>

      <a-button
        v-if="canPayWithBalance"
        block
        class="balance-btn"
        :loading="payingByBalance"
        @click="payWithBalance"
      >
        用钱包余额付 ¥{{ payInfo.amount }}（当前 ¥{{ walletBalance }}）
      </a-button>
      <a-button block class="close-btn" @click="closePay">稍后支付</a-button>
    </a-modal>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount } from 'vue'
import { formatServerTime } from '@/utils/time'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import QRCode from 'qrcode'
import PageHeader from '@/components/PageHeader.vue'
import { parseServerTime } from '@/utils/time'
import { detailText } from '@/api'
import { aiChatApi, formatTokens } from '@/api/aiChat'
import { billingApi } from '@/api/billing'
import { botsApi } from '@/api/bots'

const route = useRoute()
const router = useRouter()

const loading = ref(false)
const buyingId = ref(null)
// 渲染冒烟（SSR）里没有 router 环境，useRoute() 可能是 undefined
const tab = ref(route?.query?.tab === 'about' ? 'about' : 'logs')
const packs = ref([])
const logs = ref([])
const bots = ref([])
const walletBalance = ref(0)
const filterBot = ref(undefined)
const channel = ref('alipay')
const cardCode = ref('')
const redeeming = ref(false)

// 支付弹窗
const payOpen = ref(false)
const payInfo = ref({})
const qrImage = ref('')
const polling = ref(false)
const paidJustNow = ref(false)
const payingByBalance = ref(false)
let pollTimer = null
let pollStartedAt = 0

const account = reactive({
  balance: 0,
  total_granted: 0,
  total_used: 0,
  month: '',
  month_cost: 0,
  month_calls: 0,
  month_tokens_in: 0,
  month_tokens_out: 0,
})

const columns = [
  { title: '时间', key: 'created_at', dataIndex: 'created_at', width: 160 },
  { title: '场景', key: 'scene', dataIndex: 'scene', width: 80 },
  { title: '模型', key: 'model_code', dataIndex: 'model_code', width: 140 },
  { title: '输入', key: 'tokens_in', dataIndex: 'tokens_in', width: 90 },
  { title: '输出', key: 'tokens_out', dataIndex: 'tokens_out', width: 90 },
  { title: '消耗', key: 'cost', width: 100 },
  { title: '状态', key: 'ok', width: 200 },
]

const canPayWithBalance = computed(
  () => !paidJustNow.value && Number(payInfo.value.amount || 0) <= walletBalance.value
)

const channelLabel = (c) => ({ alipay: '支付宝', wxpay: '微信', qqpay: 'QQ 钱包' }[c] || '支付宝')

function formatTime(value) {
  if (!value) return ''
  const d = parseServerTime(value)
  if (!d || Number.isNaN(d.getTime())) return String(value)
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

async function loadAccount() {
  const [accResp, walletResp, packResp, botResp] = await Promise.all([
    aiChatApi.account(),
    billingApi.wallet(),
    aiChatApi.packs(),
    botsApi.list(),
  ])
  Object.assign(account, accResp.data)
  walletBalance.value = Number(walletResp.data?.balance ?? 0)
  packs.value = packResp.data || []
  bots.value = Array.isArray(botResp.data?.bots) ? botResp.data.bots : []
}

async function loadLogs() {
  const params = { limit: 100 }
  if (filterBot.value) params.bot_id = filterBot.value
  const resp = await aiChatApi.logs(params)
  logs.value = resp.data || []
}

async function load() {
  loading.value = true
  try {
    await Promise.all([loadAccount(), loadLogs()])
  } finally {
    loading.value = false
  }
}

/* ------------------------------ 支付 ------------------------------ */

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
    // 5 分钟没付就停，避免无意义请求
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
          message.success('支付成功，额度已到账')
          await Promise.all([loadAccount(), loadLogs()])
          window.setTimeout(() => closePay(), 1200)
        } else {
          message.warning(`订单状态：${data.status}`)
        }
      }
    } catch (e) {
      /* 轮询失败不打断，下一次再试 */
    }
  }, 2000)
}

const openPayment = async (data) => {
  payInfo.value = { ...data, channel: channel.value }
  payOpen.value = true
  paidJustNow.value = false
  await drawQr(data.qr_text)
  if (data.order_id) startPolling(data.order_id)
}

async function buy(pack) {
  buyingId.value = pack.id
  try {
    const { data } = await aiChatApi.buyPack(pack.id, 1, channel.value)
    if (data.mode === 'free' || data.mode === 'manual') {
      message.success(data.message || '已处理')
      await Promise.all([loadAccount(), loadLogs()])
      return
    }
    await openPayment(data)
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '发起支付失败，请稍后重试')
  } finally {
    buyingId.value = null
  }
}

async function payWithBalance() {
  if (!payInfo.value.order_id) return
  payingByBalance.value = true
  try {
    await billingApi.payWithBalance(payInfo.value.order_id)
    paidJustNow.value = true
    stopPolling()
    message.success('已用余额支付，额度已到账')
    await Promise.all([loadAccount(), loadLogs()])
    window.setTimeout(() => closePay(), 1000)
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '余额支付失败')
  } finally {
    payingByBalance.value = false
  }
}

const goWallet = () => router?.push('/billing')

async function redeem() {
  const code = cardCode.value.trim()
  if (!code) {
    message.warning('请输入卡密')
    return
  }
  redeeming.value = true
  try {
    const { data } = await billingApi.redeem(code)
    message.success(data.message || '兑换成功')
    cardCode.value = ''
    await Promise.all([loadAccount(), loadLogs()])
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '兑换失败，请检查卡密')
  } finally {
    redeeming.value = false
  }
}

onMounted(load)
onBeforeUnmount(stopPolling)
</script>

<style scoped>
.ai-quota {
  max-width: 1120px;
}
.stat-row {
  margin-bottom: 16px;
}
.stat-card {
  border-radius: 16px;
  height: 100%;
}
.section {
  margin-bottom: 16px;
  border-radius: 16px;
}
.pack-card {
  border-radius: 16px;
  height: 100%;
  text-align: center;
}
.pack-highlight {
  border: 2px solid #146bff;
}
.pack-name {
  font-size: 15px;
  font-weight: 700;
  margin-bottom: 6px;
}
.pack-token {
  font-size: 20px;
  font-weight: 800;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
}
.pack-bonus {
  font-size: 12px;
  color: #10b981;
  margin-top: 2px;
}
.pack-price {
  font-size: 24px;
  font-weight: 800;
  margin: 10px 0 4px;
  color: #146bff;
}
.pack-tagline {
  font-size: 12px;
  color: var(--brand-text-secondary);
  min-height: 34px;
  line-height: 1.5;
}
.pack-unit {
  font-size: 11px;
  color: var(--brand-text-secondary);
  margin-bottom: 12px;
}
.about {
  line-height: 1.9;
  font-size: 13.5px;
  max-width: 780px;
}
.about code {
  background: #f4f7fb;
  padding: 1px 6px;
  border-radius: 6px;
  font-size: 12.5px;
}
.hint {
  font-size: 12px;
  color: var(--brand-text-secondary);
  margin-left: 6px;
}
.mb {
  margin-bottom: 12px;
}
.card-divider {
  margin: 24px 0 14px;
  font-size: 13px;
  color: var(--brand-text-secondary);
}
.redeem-row {
  margin-bottom: 4px;
}
.muted {
  color: var(--brand-text-secondary);
}

/* 支付弹窗 */
.pay-head {
  text-align: center;
  margin-bottom: 12px;
}
.pay-title {
  font-size: 22px;
  font-weight: 800;
  letter-spacing: -0.02em;
}
.pay-channel {
  margin-top: 6px;
  font-size: 12px;
}
.pay-tokens {
  margin-top: 4px;
  font-size: 12px;
  color: #10b981;
  font-weight: 600;
}
.qr-box {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 240px;
  margin: 8px 0;
}
.qr-img {
  width: 240px;
  height: 240px;
  border-radius: 12px;
  border: 1px solid #edf1f7;
}
.jump-box {
  text-align: center;
}
.jump-hint {
  font-size: 13px;
  color: var(--brand-text-secondary);
  margin-bottom: 10px;
}
.qr-tip {
  text-align: center;
  font-size: 12.5px;
  color: var(--brand-text-secondary);
  margin: 0 0 10px;
}
.state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  font-size: 13px;
  min-height: 24px;
  margin-bottom: 10px;
}
.state .ok {
  color: #10b981;
  font-weight: 600;
}
.state .muted {
  color: var(--brand-text-secondary);
}
.balance-btn {
  margin-bottom: 8px;
}
.close-btn {
  border: none;
  color: var(--brand-text-secondary);
}
</style>
