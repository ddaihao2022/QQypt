<template>
  <div class="agent-page">
    <PageHeader
      title="代理中心"
      subtitle="把邀请链接发给朋友：他们买套餐 / 额度包，你自动拿分成；自己下单还打折"
    >
      <template #extra>
        <a-button :loading="loading" @click="load">刷新</a-button>
        <a-button :type="isAgent ? 'default' : 'primary'" @click="goStore">
          {{ isAgent ? '看看代理等级' : '升级成为代理' }}
        </a-button>
      </template>
    </PageHeader>

    <a-alert
      v-if="failText"
      class="degrade"
      type="warning"
      show-icon
      :message="failText"
    />

    <a-spin :spinning="loading">
      <!-- ① 等级卡 -->
      <section class="hero" :class="{ 'hero--guest': !isAgent }">
        <div class="hero-main">
          <div class="hero-eyebrow">当前代理等级</div>
          <div class="hero-name">
            {{ isAgent ? levelName : '还不是代理' }}
            <a-tag :color="isAgent ? 'blue' : 'default'">{{ isAgent ? '已开通' : '未开通' }}</a-tag>
          </div>

          <template v-if="isAgent">
            <div class="hero-meta">
              下单折扣 <strong>{{ discountText }}</strong>
              <span class="hero-sep">·</span>
              分成 <strong>{{ rateText }}</strong>
            </div>
            <!-- 折扣 / 分成分别是「买」和「卖」两个方向，分开说清楚，别让人以为二选一 -->
            <div class="hero-note">
              折扣在自己下单（套餐 / 额度包 / AI 额度包）时自动生效；分成在被邀请的朋友付款成功、订单交付后进你的钱包余额，可直接提现或继续消费。
            </div>
          </template>

          <template v-else>
            <div class="hero-meta">开通后：自己买套餐打折，朋友买套餐你拿分成</div>
            <div class="hero-note">
              升级和付款都在商城完成：打开「商城」→ 往下滑到「代理等级」→ 选一个等级付款，开通后回到这里就能看到邀请码。
            </div>
          </template>
        </div>

        <div class="hero-side">
          <template v-if="isAgent">
            <div class="hero-side-label">钱包余额（含佣金）</div>
            <div class="hero-side-value">¥{{ money(data.balance) }}</div>
          </template>
          <a-button v-else type="primary" size="large" class="hero-cta" @click="goStore">
            升级成为代理
          </a-button>
        </div>
      </section>

      <!-- ② 邀请卡 -->
      <section class="invite">
        <div class="invite-head">
          <div class="invite-title">我的邀请码</div>
          <div class="invite-tip">
            {{ isAgent ? '朋友注册时填这个码（或直接点邀请链接），就自动算你的邀请' : '成为代理后才有邀请码；开通后再回来拿' }}
          </div>
        </div>

        <div class="invite-body">
          <div class="code-box" :class="{ 'code-box--empty': !inviteCode }">
            <span class="code-text">{{ inviteCode || '——' }}</span>
            <a-button
              v-if="inviteCode"
              class="code-btn"
              size="small"
              @click="copy(inviteCode, '邀请码已复制')"
            >
              <CopyOutlined /> 复制
            </a-button>
            <a-button
              v-else
              class="code-btn"
              type="primary"
              size="small"
              :loading="creating"
              @click="createCode"
            >
              生成邀请码
            </a-button>
          </div>

          <div class="link-row">
            <a-input :value="inviteUrl" readonly placeholder="还没有邀请链接，先拿到邀请码" />
            <a-button :disabled="!inviteUrl" @click="copy(inviteUrl, '邀请链接已复制')">
              <LinkOutlined /> 复制链接
            </a-button>
          </div>
        </div>
      </section>

      <!-- ③ 四个数字 -->
      <div class="stats">
        <article v-for="item in stats" :key="item.key" class="stat">
          <div class="stat-label">{{ item.label }}</div>
          <div class="stat-value">{{ item.value }}</div>
          <div class="stat-sub">{{ item.sub }}</div>
        </article>
      </div>

      <!-- ④ 分成流水 -->
      <section class="flow">
        <div class="flow-head">
          <div>
            <div class="flow-title">分成流水</div>
            <div class="flow-tip">{{ allMode ? '全部分成记录（分页）' : '最近 10 条分成记录' }}</div>
          </div>
          <a-button size="small" @click="toggleAll">
            {{ allMode ? '只看最近 10 条' : '查看全部流水' }}
          </a-button>
        </div>

        <a-table
          :columns="columns"
          :data-source="rows"
          :loading="flowLoading"
          :pagination="allMode ? pagination : false"
          :row-key="rowKey"
          size="middle"
          @change="onTableChange"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'created_at'">{{ formatTime(record.created_at) }}</template>
            <template v-else-if="column.key === 'buyer'">{{ record.buyer || record.username || '-' }}</template>
            <template v-else-if="column.key === 'order_no'">{{ record.order_no || '-' }}</template>
            <template v-else-if="column.key === 'rate'">{{ pct(record.rate) }}</template>
            <template v-else-if="column.key === 'amount'">
              <span class="flow-amount">+¥{{ money(record.amount) }}</span>
            </template>
          </template>

          <template #emptyText>
            <a-empty :image="Empty.PRESENTED_IMAGE_SIMPLE">
              <template #description>
                <div class="empty-title">还没有分成记录</div>
                <div class="empty-tip">把邀请链接发给朋友，他们买套餐 / 额度包你就有分成。</div>
              </template>
              <a-button v-if="inviteUrl" size="small" @click="copy(inviteUrl, '邀请链接已复制')">
                复制邀请链接
              </a-button>
            </a-empty>
          </template>
        </a-table>
      </section>
    </a-spin>
  </div>
</template>

<script setup>
/**
 * 代理中心：等级 / 折扣 / 分成比例 / 邀请码 / 邀请数据 / 分成流水。
 *
 * 数据全部来自 GET /v1/agent/me（含最近 10 条分成）；「查看全部流水」再走
 * GET /v1/agent/commissions 分页。后端端点可能还没上线，所以请求都标了 silent，
 * 失败时页面自己降级成空态 + 一句人话，不弹红色 toast、更不白屏。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Empty, message } from 'ant-design-vue'
import { CopyOutlined, LinkOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { agentApi } from '@/api/agent'
import { formatDateTime } from '@/utils/time'

const router = useRouter()

const loading = ref(false)
const flowLoading = ref(false)
const creating = ref(false)
const failText = ref('')
const allMode = ref(false)
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const allRows = ref([])

const data = ref({
  is_agent: false,
  level: null,
  invite_code: '',
  invite_url: '',
  invitees: 0,
  orders: 0,
  sales_total: 0,
  commission_total: 0,
  balance: 0,
  recent: [],
})

const columns = [
  { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 170 },
  { title: '买家', dataIndex: 'buyer', key: 'buyer' },
  { title: '订单号', dataIndex: 'order_no', key: 'order_no' },
  { title: '费率', dataIndex: 'rate', key: 'rate', width: 100 },
  { title: '金额', dataIndex: 'amount', key: 'amount', width: 120, align: 'right' },
]

// ---------------- 纯格式化（先定义，下面的 computed 要用） ----------------
const num = (v) => Number(v || 0).toLocaleString('zh-CN')
const money = (v) => Number(v || 0).toFixed(2)
const pct = (v) => `${(Number(v || 0) * 100).toFixed(0)}%`
const formatTime = (v) => formatDateTime(v) || '-'
// 不用 rowKey 的 index 参数（ant-design-vue 已标记 deprecated），只用稳定字段拼
const rowKey = (r) =>
  r.id || r.order_no || `${r.created_at || ''}-${r.buyer || ''}-${r.amount ?? ''}`

// 0.9 → 「9 折」，0.95 → 「9.5 折」；0 或缺字段就写「无」
const discountTextOf = (discount) => {
  const d = Number(discount || 0)
  if (!d) return '无折扣'
  const zhe = Math.round(d * 100) / 10
  return `${String(zhe).replace(/\.0$/, '')} 折`
}

// 404 / 500 / 断网都收敛成一句人话，不把「请求失败」这种话丢给用户
const degradeTextOf = (error) => {
  const status = error?.response?.status
  if (status === 404) return '代理中心的数据接口还没上线（404），先按空状态显示；稍后点「刷新」再试。'
  if (status === 403) return '当前账号没有代理中心权限（403），功能开放后再来。'
  if (status >= 500) return '服务端暂时出错（500），先按空状态显示；稍后点「刷新」再试。'
  if (status) return `数据没取到（${status}），先按空状态显示；稍后点「刷新」再试。`
  return '网络好像断了，先按空状态显示；连上后点「刷新」再试。'
}

// ---------------- 派生数据 ----------------
const isAgent = computed(() => Boolean(data.value.is_agent))
const levelName = computed(() => data.value.level?.name || '未分配等级')
const discountText = computed(() => discountTextOf(data.value.level?.discount))
const rateText = computed(() => pct(data.value.level?.commission_rate))
const inviteCode = computed(() => String(data.value.invite_code || '').toUpperCase())
const inviteUrl = computed(() => data.value.invite_url || '')

const stats = computed(() => [
  {
    key: 'invitees',
    label: '邀请人数',
    value: num(data.value.invitees),
    sub: '用你的码注册成功的人',
  },
  {
    key: 'orders',
    label: '成交订单',
    value: num(data.value.orders),
    sub: '被邀请用户的付费订单',
  },
  {
    key: 'sales_total',
    label: '成交额',
    value: `¥${money(data.value.sales_total)}`,
    sub: '被邀请用户实付合计',
  },
  {
    key: 'commission_total',
    label: '累计佣金',
    value: `¥${money(data.value.commission_total)}`,
    sub: `钱包余额 ¥${money(data.value.balance)}`,
  },
])

const rows = computed(() => {
  if (allMode.value) return allRows.value
  const recent = data.value.recent
  return Array.isArray(recent) ? recent : []
})

const pagination = computed(() => ({
  current: page.value,
  pageSize: pageSize.value,
  total: total.value,
  showSizeChanger: false,
  showTotal: (t) => `共 ${t} 条`,
}))

// ---------------- 交互 ----------------
const goStore = () => router.push('/billing/store')

const copy = async (text, tip) => {
  const value = String(text || '').trim()
  if (!value) {
    message.warning('还没有可复制的内容')
    return
  }
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(value)
    } else {
      // 非 https / 老浏览器兜底：textarea + execCommand，和 AddBot 一样的写法
      const el = document.createElement('textarea')
      el.value = value
      el.setAttribute('readonly', '')
      el.style.position = 'fixed'
      el.style.opacity = '0'
      document.body.appendChild(el)
      el.select()
      document.execCommand('copy')
      document.body.removeChild(el)
    }
    message.success(tip || '已复制')
  } catch (e) {
    message.error('复制失败，请手动选中复制')
  }
}

const load = async () => {
  loading.value = true
  failText.value = ''
  try {
    const res = await agentApi.me()
    const body = res?.data || {}
    data.value = {
      ...data.value,
      ...body,
      // recent 后端可能没给（非代理或老接口），统一成数组，模板里不用再判空
      recent: Array.isArray(body.recent) ? body.recent : [],
    }
  } catch (error) {
    failText.value = degradeTextOf(error)
  } finally {
    loading.value = false
  }
}

const loadAll = async (target = 1) => {
  flowLoading.value = true
  page.value = target
  try {
    const res = await agentApi.commissions({
      skip: (target - 1) * pageSize.value,
      limit: pageSize.value,
    })
    const body = res?.data
    const items = Array.isArray(body) ? body : body?.items || body?.list || []
    allRows.value = items
    if (Array.isArray(body)) {
      // 后端 /agent/commissions 直接返回裸数组（没有 total）：
      // 满页就多给一页「下一页」，不满页说明到底了，别让分页一直翻空白页
      total.value =
        (target - 1) * pageSize.value + items.length + (items.length >= pageSize.value ? 1 : 0)
    } else {
      total.value = Number(body?.total || items.length || 0)
    }
    failText.value = ''
  } catch (error) {
    allRows.value = []
    total.value = 0
    failText.value = degradeTextOf(error)
  } finally {
    flowLoading.value = false
  }
}

const toggleAll = async () => {
  allMode.value = !allMode.value
  if (allMode.value) await loadAll(1)
}

const onTableChange = (pag) => {
  if (!allMode.value) return
  loadAll(Number(pag?.current || 1))
}

const createCode = async () => {
  creating.value = true
  try {
    const res = await agentApi.createInviteCode()
    const code = String(res?.data?.invite_code || '').toUpperCase()
    if (!code) {
      message.error('邀请码没生成成功，稍后再试')
      return
    }
    data.value.invite_code = code
    if (res?.data?.invite_url) data.value.invite_url = res.data.invite_url
    failText.value = ''
    message.success('邀请码已生成')
  } catch (error) {
    // 非代理 / 端点未上线都会走到这里，说清楚原因比「请求失败」有用
    const status = error?.response?.status
    if (status === 404) {
      message.warning('邀请码接口还没上线，稍后再试')
    } else if (status === 403) {
      message.warning('先开通代理等级才能生成邀请码')
    } else {
      message.error('邀请码生成失败，稍后再试')
    }
  } finally {
    creating.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.agent-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.degrade {
  border-radius: 14px;
}

/* ---------------- ① 等级卡 ---------------- */
.hero {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  padding: 24px;
  border-radius: var(--brand-radius-card);
  background: linear-gradient(120deg, #0b3fd6 0%, #146bff 55%, #2f8bff 100%);
  color: #fff;
  flex-wrap: wrap;
}

/* 非代理：用浅底，避免「已开通」的错觉 */
.hero--guest {
  background: var(--brand-surface);
  border: 1px solid var(--brand-border);
  color: var(--brand-text);
}

.hero-main {
  min-width: 0;
  flex: 1 1 420px;
}

.hero-eyebrow {
  font-size: 11.5px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  opacity: 0.78;
}

.hero-name {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 6px 0 8px;
  font-size: 24px;
  font-weight: 900;
  letter-spacing: -0.03em;
}

.hero-meta {
  font-size: 13.5px;
  opacity: 0.94;
}

.hero-meta strong {
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}

.hero-sep {
  margin: 0 6px;
  opacity: 0.6;
}

.hero-note {
  margin-top: 10px;
  font-size: 12.5px;
  line-height: 1.7;
  opacity: 0.82;
  max-width: 640px;
}

.hero-side {
  flex: 0 0 auto;
  text-align: right;
}

.hero-side-label {
  font-size: 11.5px;
  opacity: 0.78;
}

.hero-side-value {
  margin-top: 2px;
  font-size: 30px;
  font-weight: 900;
  letter-spacing: -0.03em;
  font-variant-numeric: tabular-nums;
}

.hero-cta {
  height: 44px;
  font-weight: 800;
}

/* ---------------- ② 邀请卡 ---------------- */
.invite {
  padding: 20px 24px;
  border-radius: var(--brand-radius-card);
  background: var(--brand-surface);
  border: 1px solid var(--brand-border);
}

.invite-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.invite-title {
  font-size: 15px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: var(--brand-text);
}

.invite-tip {
  font-size: 12.5px;
  color: var(--brand-text-tertiary);
}

.invite-body {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-top: 14px;
  flex-wrap: wrap;
}

.code-box {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  padding: 8px 12px 8px 18px;
  border-radius: var(--brand-radius-control);
  background: var(--brand-blue-soft);
  border: 1px dashed rgba(20, 107, 255, 0.4);
}

.code-box--empty {
  background: var(--brand-cloud);
  border-color: var(--brand-border);
}

.code-text {
  font-size: 24px;
  font-weight: 900;
  letter-spacing: 0.16em;
  color: var(--brand-blue);
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}

.code-box--empty .code-text {
  color: var(--brand-text-tertiary);
  letter-spacing: 0.08em;
}

.link-row {
  flex: 1 1 320px;
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

/* ---------------- ③ 数字卡 ---------------- */
.stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.stat {
  padding: 16px 18px;
  border-radius: 16px;
  background: var(--brand-surface);
  border: 1px solid var(--brand-border);
  transition: transform 0.18s var(--brand-ease), box-shadow 0.18s var(--brand-ease);
}

.stat:hover {
  transform: translateY(-2px);
  box-shadow: var(--brand-shadow-hover);
}

.stat-label {
  font-size: 12px;
  color: var(--brand-text-tertiary);
}

.stat-value {
  margin: 6px 0 4px;
  font-size: 26px;
  font-weight: 900;
  letter-spacing: -0.03em;
  color: var(--brand-text);
  font-variant-numeric: tabular-nums;
}

.stat-sub {
  font-size: 11.5px;
  color: var(--brand-text-tertiary);
}

/* ---------------- ④ 流水 ---------------- */
.flow {
  padding: 20px 24px 8px;
  border-radius: var(--brand-radius-card);
  background: var(--brand-surface);
  border: 1px solid var(--brand-border);
}

.flow-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}

.flow-title {
  font-size: 15px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: var(--brand-text);
}

.flow-tip {
  margin-top: 2px;
  font-size: 12px;
  color: var(--brand-text-tertiary);
}

.flow-amount {
  font-weight: 800;
  color: #12b981;
  font-variant-numeric: tabular-nums;
}

.empty-title {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--brand-text-secondary);
}

.empty-tip {
  margin-top: 4px;
  font-size: 12.5px;
  color: var(--brand-text-tertiary);
}

@media (max-width: 1100px) {
  .stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 768px) {
  .hero {
    padding: 18px;
    gap: 16px;
  }
  .hero-name {
    font-size: 20px;
  }
  .hero-side {
    text-align: left;
  }
  .hero-cta {
    width: 100%;
  }
  .invite,
  .flow {
    padding: 16px 14px;
  }
  .code-text {
    font-size: 20px;
  }
  .stats {
    gap: 10px;
  }
  .stat-value {
    font-size: 22px;
  }
}
</style>
