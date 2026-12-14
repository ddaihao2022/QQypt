<template>
  <div class="admin-agents">
    <PageHeader
      title="代理与分成"
      subtitle="等级表看折扣与分成比例，代理列表看每个人的邀请与成交；新增/修改等级在「资金管理 → 代理等级」"
    >
      <template #extra>
        <a-button :loading="loading" @click="reload">刷新</a-button>
        <a-button @click="go('/admin/billing')">管理代理等级</a-button>
      </template>
    </PageHeader>

    <a-alert
      v-if="degradeText"
      class="degrade"
      type="warning"
      show-icon
      :message="degradeText"
    />

    <!-- 等级表：只读，写入统一在资金管理页，避免两处都能改 -->
    <a-card class="block" :bordered="false" title="代理等级">
      <template #extra>
        <span class="hint">分成比例按「订单实付 × 费率」算，订单交付成功后进代理钱包</span>
      </template>
      <a-table
        size="middle"
        :columns="levelColumns"
        :data-source="levels"
        :loading="levelLoading"
        :pagination="false"
        row-key="id"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'discount'">{{ zhe(record.discount) }}</template>
          <template v-else-if="column.key === 'price'">¥{{ money(record.price) }}</template>
          <template v-else-if="column.key === 'commission_rate'">{{ rate(record.commission_rate) }}</template>
          <template v-else-if="column.key === 'enabled'">
            <a-tag :color="record.enabled ? 'green' : 'default'">
              {{ record.enabled ? '启用' : '停用' }}
            </a-tag>
          </template>
        </template>
        <template #emptyText>
          <a-empty :image="Empty.PRESENTED_IMAGE_SIMPLE" description="还没有代理等级，去「资金管理 → 代理等级」新增" />
        </template>
      </a-table>
    </a-card>

    <!-- 代理列表 -->
    <a-card class="block" :bordered="false" title="代理列表">
      <template #extra>
        <a-input-search
          v-model:value="search"
          placeholder="按用户名筛选"
          style="width: 220px"
          allow-clear
        />
      </template>
      <a-table
        size="middle"
        :columns="columns"
        :data-source="filtered"
        :loading="loading"
        :pagination="{ pageSize: 20, showSizeChanger: false, showTotal: (t) => `共 ${t} 个代理` }"
        row-key="key"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'username'">
            <span class="uname">{{ record.username }}</span>
          </template>
          <template v-else-if="column.key === 'level_name'">
            <a-tag :color="record.level_name === '未分配' ? 'default' : 'blue'">
              {{ record.level_name }}
            </a-tag>
          </template>
          <template v-else-if="column.key === 'invitees'">{{ num(record.invitees) }}</template>
          <template v-else-if="column.key === 'sales_total'">
            <span v-if="record.sales_total === null" class="muted" title="后端暂未返回成交额">
              —
            </span>
            <span v-else>¥{{ money(record.sales_total) }}</span>
          </template>
          <template v-else-if="column.key === 'commission_total'">
            <span class="commission">¥{{ money(record.commission_total) }}</span>
          </template>
        </template>
        <template #emptyText>
          <a-empty
            :image="Empty.PRESENTED_IMAGE_SIMPLE"
            description="还没有代理：用户在商城开通代理等级后会自动出现在这里"
          />
        </template>
      </a-table>
    </a-card>
  </div>
</template>

<script setup>
/**
 * 管理端「代理与分成」：等级表 + 代理列表。
 *
 * 代理列表来自 GET /api/v1/admin/agents；后端还在并行开发，字段名可能先给
 * invitees 再改 invitee_count，所以这里统一 normalize 一层，缺字段按 0 显示，
 * 端点没上线就整页降级成空态 + 一句人话（不白屏、不弹一堆红字）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Empty } from 'ant-design-vue'
import PageHeader from '@/components/PageHeader.vue'
import { agentApi } from '@/api/agent'

const router = useRouter()

const loading = ref(false)
const levelLoading = ref(false)
const search = ref('')
const degradeText = ref('')
const levels = ref([])
const agents = ref([])

const levelColumns = [
  { title: '等级', dataIndex: 'name', key: 'name' },
  { title: '折扣', dataIndex: 'discount', key: 'discount', width: 110 },
  { title: '升级价', dataIndex: 'price', key: 'price', width: 120 },
  { title: '分成', dataIndex: 'commission_rate', key: 'commission_rate', width: 110 },
  { title: '优先级', dataIndex: 'priority', key: 'priority', width: 100 },
  { title: '状态', dataIndex: 'enabled', key: 'enabled', width: 100 },
]

const columns = [
  { title: '用户名', dataIndex: 'username', key: 'username' },
  { title: '等级', dataIndex: 'level_name', key: 'level_name', width: 140 },
  { title: '邀请人数', dataIndex: 'invitees', key: 'invitees', width: 110, align: 'right' },
  { title: '成交额', dataIndex: 'sales_total', key: 'sales_total', width: 140, align: 'right' },
  { title: '累计佣金', dataIndex: 'commission_total', key: 'commission_total', width: 140, align: 'right' },
]

// ---------------- 格式化 ----------------
const num = (v) => Number(v || 0).toLocaleString('zh-CN')
const money = (v) => Number(v || 0).toFixed(2)
const rate = (v) => `${(Number(v || 0) * 100).toFixed(0)}%`
// 0.9 → 9 折，0.95 → 9.5 折
const zhe = (v) => {
  const d = Number(v || 0)
  if (!d) return '无折扣'
  return `${String(Math.round(d * 100) / 10).replace(/\.0$/, '')} 折`
}

// 后端字段名可能漂：多个候选键取第一个有值的数字
const pickNumber = (row, keys) => {
  for (const k of keys) {
    const v = row?.[k]
    if (v !== undefined && v !== null && v !== '') return Number(v) || 0
  }
  return 0
}

// 缺字段时返回 null（表格显示「—」），不要拿 0 假装「成交额为 0」
const pickOptional = (row, keys) => {
  for (const k of keys) {
    const v = row?.[k]
    if (v !== undefined && v !== null && v !== '') return Number(v) || 0
  }
  return null
}

const normalizeAgent = (row, index) => ({
  key: row?.id ?? `agent-${index}`,
  id: row?.id ?? null,
  username: row?.username || row?.user?.username || row?.name || '-',
  level_name: row?.level?.name || row?.level_name || row?.agent_level_name || '未分配',
  invitees: pickNumber(row, ['invitees', 'invitee_count', 'invited_count', 'invites', 'subuser_count']),
  // GET /admin/agents 目前只给 invitees / commission_total，没有 sales_total：
  // 有就显示金额，没有显示「—」，避免把「后端还没给」误读成「一分钱没成交」
  sales_total: pickOptional(row, ['sales_total', 'total_sales', 'sales', 'gmv']),
  commission_total: pickNumber(row, ['commission_total', 'total_commission', 'commission']),
})

const pickList = (body) => {
  if (Array.isArray(body)) return body
  return body?.items || body?.list || body?.agents || []
}

const degradeTextOf = (error, what) => {
  const status = error?.response?.status
  if (status === 404) return `${what}接口还没上线（404），先按空状态显示；稍后点「刷新」再试。`
  if (status === 403) return `当前账号没有${what}权限（403）。`
  if (status >= 500) return `${what}加载出错（500），先按空状态显示；稍后点「刷新」再试。`
  if (status) return `${what}没取到（${status}），先按空状态显示；稍后点「刷新」再试。`
  return `网络断了，${what}先按空状态显示；连上后点「刷新」再试。`
}

const filtered = computed(() => {
  const q = String(search.value || '').trim().toLowerCase()
  if (!q) return agents.value
  return agents.value.filter((a) => String(a.username || '').toLowerCase().includes(q))
})

// ---------------- 加载 ----------------
const go = (path) => router.push(path)

const loadAgents = async () => {
  loading.value = true
  try {
    const res = await agentApi.adminList()
    agents.value = pickList(res?.data).map(normalizeAgent)
    degradeText.value = ''
  } catch (error) {
    agents.value = []
    degradeText.value = degradeTextOf(error, '代理列表')
  } finally {
    loading.value = false
  }
}

const loadLevels = async () => {
  levelLoading.value = true
  try {
    const res = await agentApi.adminLevels()
    levels.value = pickList(res?.data)
  } catch (error) {
    levels.value = []
    // 等级表和代理列表共用一条提示，避免页面上叠两条 warning
    if (!degradeText.value) degradeText.value = degradeTextOf(error, '代理等级')
  } finally {
    levelLoading.value = false
  }
}

const reload = async () => {
  degradeText.value = ''
  await Promise.all([loadLevels(), loadAgents()])
}

onMounted(reload)
</script>

<style scoped>
.admin-agents {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.degrade {
  border-radius: 14px;
}

.block {
  border-radius: var(--brand-radius-card);
  border: 1px solid var(--brand-border);
}

.block :deep(.ant-card-head) {
  border-bottom: 1px solid var(--brand-border-soft);
}

.hint {
  font-size: 12px;
  color: var(--brand-text-tertiary);
}

.uname {
  font-weight: 600;
  color: var(--brand-text);
}

.commission {
  font-weight: 800;
  color: #12b981;
  font-variant-numeric: tabular-nums;
}

.muted {
  color: var(--brand-text-tertiary);
}
</style>
