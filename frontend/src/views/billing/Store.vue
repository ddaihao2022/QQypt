<template>
  <div>
    <PageHeader title="商城" subtitle="配额包与代理等级；下单后需管理员确认到账，权益才会生效">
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
      message="余额不足先去「钱包」充值"
      description="支付走人工确认：下单后到钱包页点「去支付」拿到订单号，管理员确认到账后权益自动到账。"
    />

    <!-- 账户共享额度：账户下所有机器人共用一个池，一次发送只扣一个池 -->
    <div class="quota-bar">
      <div class="quota-main">
        <span class="quota-label">当前账户共享额度剩余</span>
        <span class="quota-value">{{ accountQuota.balance.toLocaleString() }} 条</span>
        <span class="quota-sub">所有机器人通用 · 不重复扣费 · 套餐额度用尽后仍可继续发送</span>
        <span v-if="accountQuotaLoaded" class="quota-validity">{{ accountQuotaValidity }}</span>
        <a-tag v-if="accountQuota.expired" color="orange" class="quota-tag">
          已到期 · 续费后自动恢复
        </a-tag>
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
            <!-- 额度有效期以订阅到期日为基准（续费自动顺延）；没订阅时才按包上的天数 -->
            <div class="pkg-meta pkg-validity">
              有效期跟随订阅到期日
              <template v-if="section.scope === 'account'">（没订阅时长期有效，不按天回收）</template>
              <template v-else-if="p.days">（无订阅时 {{ p.days }} 天）</template>
            </div>
            <div class="pkg-meta pkg-can-send">买了就能发：套餐额度用尽也不影响</div>
            <div v-if="p.description" class="muted">{{ p.description }}</div>
            <a-button
              type="primary"
              block
              style="margin-top: 12px"
              :loading="buying === `pkg-${p.id}`"
              @click="buyPackage(p)"
            >
              购买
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
            :loading="buying === `level-${l.id}`"
            @click="buyLevel(l)"
          >
            {{ wallet.agent_level_id === l.id ? '已是该等级' : '升级' }}
          </a-button>
        </a-card>
      </a-col>
    </a-row>

    <a-card v-if="lastOrder" size="small" title="刚创建的订单" style="margin-top: 24px">
      <a-descriptions :column="2" size="small" bordered>
        <a-descriptions-item label="订单号">{{ lastOrder.order_no }}</a-descriptions-item>
        <a-descriptions-item label="金额">¥ {{ lastOrder.final_amount.toFixed(2) }}</a-descriptions-item>
        <a-descriptions-item label="状态">{{ lastOrder.status }}</a-descriptions-item>
        <a-descriptions-item label="内容">{{ lastOrder.title }}</a-descriptions-item>
      </a-descriptions>
      <a-space style="margin-top: 12px">
        <a-button size="small" type="primary" @click="payLast">去支付</a-button>
        <a-button size="small" @click="$router.push('/billing')">去钱包看订单</a-button>
      </a-space>
    </a-card>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { formatDate } from '@/utils/time'
import { message } from 'ant-design-vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { billingApi } from '@/api/billing'

const loading = ref(false)
const buying = ref('')
const bots = ref([])
const botId = ref(null)
const packages = ref([])
const levels = ref([])
const wallet = ref({ balance: 0, agent_level_id: null })
const lastOrder = ref(null)
// 账户共享额度（账户下所有机器人共用一个池）；端点没上线时保持 0，不影响其它区块
const accountQuota = ref({
  balance: 0,
  total_granted: 0,
  total_used: 0,
  expires_at: null,
  expired: false,
})
// 端点拿不到时别硬写「长期有效」：有效期这一行整体不显示
const accountQuotaLoaded = ref(false)

// 额度有效期以订阅到期日为基准（续费自动顺延）；没有到期时间就是不过期
const accountQuotaValidity = computed(() => {
  const raw = accountQuota.value.expires_at
  if (!raw) return '长期有效'
  const day = formatDate(raw)
  return day ? `有效期至 ${day}（跟随订阅）` : '长期有效'
})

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
      expires_at: data?.expires_at || null,
      expired: data?.expired === true,
    }
    accountQuotaLoaded.value = true
  } catch (e) {
    accountQuota.value = {
      balance: 0,
      total_granted: 0,
      total_used: 0,
      expires_at: null,
      expired: false,
    }
    accountQuotaLoaded.value = false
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
      days: Number(x.days) || 0,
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

const buyPackage = async (p) => {
  const isAccount = scopeOf(p) === 'account'
  // 只有机器人专属包才需要选机器人；账户共享包不绑机器人
  if (!isAccount && !botId.value) {
    message.warning('请先选择机器人（机器人专属额度包要绑定一台机器人）')
    return
  }
  buying.value = `pkg-${p.id}`
  try {
    const payload = { kind: 'quota_package', target_id: p.id }
    if (!isAccount) payload.bot_id = botId.value
    const res = await billingApi.createOrder(payload)
    lastOrder.value = res.data
    message.success('订单已创建，去支付')
  } catch (e) {
    /* ignore */
  } finally {
    buying.value = ''
  }
}

const buyLevel = async (l) => {
  buying.value = `level-${l.id}`
  try {
    const res = await billingApi.createOrder({ kind: 'agent_upgrade', target_id: l.id })
    lastOrder.value = res.data
    message.success('订单已创建，去支付')
  } catch (e) {
    /* ignore */
  } finally {
    buying.value = ''
  }
}

const payLast = async () => {
  if (!lastOrder.value) return
  try {
    // 有易支付就用（回调自动到账），否则退回人工确认
    const res0 = await billingApi.wallet()
    const yipay = (res0.data?.providers || []).find((p) => p.key === 'yipay' && p.available)
    const res = await billingApi.payOrder(lastOrder.value.id, yipay ? 'yipay' : 'manual')
    const data = res.data || {}
    if (data.mode === 'redirect' && data.pay_url) {
      window.open(data.pay_url, '_blank', 'noopener')
      message.info('已打开收银台，付完款会自动到账')
    } else {
      message.info(data.message || '等待管理员确认')
    }
    lastOrder.value = { ...lastOrder.value, status: data.status }
  } catch (e) {
    /* ignore */
  }
}

onMounted(load)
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
/* 额度有效期：跟随订阅到期日，或长期有效（没有到期时间） */
.quota-validity {
  font-size: 12px;
  color: var(--brand-text-secondary);
  font-variant-numeric: tabular-nums;
}
.quota-tag {
  margin: 0;
  font-size: 11px;
  line-height: 18px;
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
/* 额度有效期规则：和额度数字分开一行，避免和「额度 +N 条」挤在一起看错 */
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
  margin-top: 6px;
}
</style>
