<template>
  <div>
    <PageHeader title="商城" subtitle="配额包与代理等级；下单后需管理员确认到账，权益才会生效">
      <template #extra>
        <a-select
          v-model:value="botId"
          style="width: 240px"
          placeholder="选择机器人（买配额包用）"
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

    <h3 class="section">配额包</h3>
    <a-empty v-if="!packages.length && !loading" description="还没有可购买的配额包" />
    <a-row v-else :gutter="[16, 16]">
      <a-col v-for="p in packages" :key="p.id" :xs="24" :md="12" :xl="8">
        <a-card size="small" hoverable>
          <div class="pkg-name">{{ p.name }}</div>
          <div class="pkg-price">¥ {{ p.price.toFixed(2) }}</div>
          <div class="pkg-meta">
            额度 +{{ p.messages.toLocaleString() }} 条 · 有效 {{ p.days }} 天
          </div>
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

const botOptions = computed(() =>
  bots.value.map((b) => ({ label: `${b.name || b.bappid || b.appid}`, value: b.id })),
)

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
    packages.value = (p.data || []).map((x) => ({ ...x, price: Number(x.price) || 0 }))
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
}

const buyPackage = async (p) => {
  if (!botId.value) {
    message.warning('请先选择机器人')
    return
  }
  buying.value = `pkg-${p.id}`
  try {
    const res = await billingApi.createOrder({
      kind: 'quota_package',
      target_id: p.id,
      bot_id: botId.value,
    })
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
.section {
  font-size: 16px;
  font-weight: 600;
  margin: 4px 0 12px;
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
  color: var(--apple-blue);
  font-variant-numeric: tabular-nums;
}
.pkg-meta {
  font-size: 12.5px;
  color: var(--apple-text-secondary);
}
.current {
  border-color: #30d158 !important;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
  margin-top: 6px;
}
</style>
