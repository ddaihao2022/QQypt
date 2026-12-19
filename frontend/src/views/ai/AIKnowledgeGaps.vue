<template>
  <div class="gap-radar">
    <PageHeader
      title="知识盲区雷达"
      subtitle="把 AI 回答时知识库没覆盖到、或真正需要人工接手的问题都记下来，方便回头补资料、看资料补得怎么样"
    >
      <template #extra>
        <a-button :loading="loading" @click="refresh">
          <ReloadOutlined />
          刷新
        </a-button>
      </template>
    </PageHeader>

    <a-card :bordered="false" class="section filter-card">
      <div class="filter-row">
        <div class="filter-item">
          <span class="filter-label">机器人</span>
          <a-select
            v-model:value="botId"
            placeholder="全部机器人"
            style="width: 240px"
            allow-clear
            show-search
            option-filter-prop="label"
            :loading="botsLoading"
            @change="load"
          >
            <a-select-option v-for="b in bots" :key="b.id" :value="b.id" :label="botOptionLabel(b)">
              {{ botOptionLabel(b) }}
            </a-select-option>
          </a-select>
        </div>
        <div class="filter-item">
          <span class="filter-label">状态</span>
          <a-select
            v-model:value="statusFilter"
            placeholder="全部状态"
            style="width: 160px"
            allow-clear
            @change="load"
          >
            <a-select-option v-for="s in statusOptions" :key="s.value" :value="s.value">
              {{ s.label }}
            </a-select-option>
          </a-select>
        </div>
        <div class="filter-item">
          <span class="filter-label">时间范围</span>
          <a-radio-group v-model:value="days" button-style="solid" @change="load">
            <a-radio-button v-for="opt in dayOptions" :key="opt.value" :value="opt.value">
              {{ opt.label }}
            </a-radio-button>
          </a-radio-group>
        </div>
        <span class="filter-spacer" />
        <span class="hint">
          <template v-if="loadedAtText">更新于 {{ loadedAtText }} · </template>
          共 {{ fmtInt(stats.total) }} 条 · 待处理 {{ fmtInt(stats.open) }} 条
        </span>
      </div>
    </a-card>

    <a-alert
      v-if="loadError"
      type="error"
      show-icon
      class="section-gap"
      :message="loadError"
      description="页面会先按空数据展示；后端服务或网络恢复后点「刷新」即可。"
    >
      <template #action>
        <a-button size="small" type="primary" @click="refresh">重试</a-button>
      </template>
    </a-alert>

    <!-- 四张指标卡 -->
    <a-row :gutter="16" class="metric-row">
      <a-col :xs="24" :sm="12" :xl="6" class="metric-col">
        <a-card :bordered="false" class="metric-card">
          <div class="metric-head">
            <span class="metric-title">盲区总数</span>
            <a-tooltip title="所选时间范围内记录的问题总数。">
              <QuestionCircleOutlined class="metric-info" />
            </a-tooltip>
          </div>
          <div class="metric-value" :class="{ 'is-empty': stats.total === 0 }">
            {{ fmtInt(stats.total) }}
          </div>
          <div class="metric-sub">近 {{ fmtInt(stats.days) }} 天累计记录</div>
        </a-card>
      </a-col>

      <a-col :xs="24" :sm="12" :xl="6" class="metric-col">
        <a-card :bordered="false" class="metric-card">
          <div class="metric-head">
            <span class="metric-title">待处理</span>
            <a-tooltip title="还没标记为「已解决」或「误报」的问题，优先补这些。">
              <QuestionCircleOutlined class="metric-info" />
            </a-tooltip>
          </div>
          <div class="metric-value" :class="{ 'is-empty': stats.open === 0 }">
            {{ fmtInt(stats.open) }}
          </div>
          <div class="metric-sub">需要补资料或人工跟进</div>
        </a-card>
      </a-col>

      <a-col :xs="24" :sm="12" :xl="6" class="metric-col">
        <a-card :bordered="false" class="metric-card">
          <div class="metric-head">
            <span class="metric-title">已解决</span>
            <a-tooltip title="已确认补上资料、不再属于盲区的问题。">
              <QuestionCircleOutlined class="metric-info" />
            </a-tooltip>
          </div>
          <div class="metric-value" :class="{ 'is-empty': stats.resolved === 0 }">
            {{ fmtInt(stats.resolved) }}
          </div>
          <div class="metric-sub">资料补齐后关闭</div>
        </a-card>
      </a-col>

      <a-col :xs="24" :sm="12" :xl="6" class="metric-col">
        <a-card :bordered="false" class="metric-card">
          <div class="metric-head">
            <span class="metric-title">误报 / 忽略</span>
            <a-tooltip title="确认不是真正的盲区（如寒暄、边界抖动）而忽略的记录。">
              <QuestionCircleOutlined class="metric-info" />
            </a-tooltip>
          </div>
          <div class="metric-value" :class="{ 'is-empty': stats.ignored === 0 }">
            {{ fmtInt(stats.ignored) }}
          </div>
          <div class="metric-sub">不作为补资料依据</div>
        </a-card>
      </a-col>
    </a-row>

    <div class="report-note">
      <InfoCircleOutlined />
      <span>
        盲区只在「知识库检索零命中」或「真正触发人工接管」时记录，寒暄与普通回答不会误记；同一机器人同一问题在 10 分钟内只记一条。
      </span>
    </div>

    <!-- 按来源分布 -->
    <a-card :bordered="false" class="section">
      <template #title>按来源分布</template>
      <template #extra>
        <span class="hint">共 {{ sourceRows.length }} 类来源</span>
      </template>
      <a-table
        :columns="sourceColumns"
        :data-source="sourceRows"
        :loading="loading"
        :pagination="false"
        :locale="{ emptyText: '所选范围内暂无来源数据' }"
        size="small"
        :row-key="(r) => r.reason"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'reason'">
            <a-tag :color="sourceColor(record.reason)">{{ sourceText(record.reason) }}</a-tag>
          </template>
          <template v-else>{{ fmtInt(record.count) }}</template>
        </template>
      </a-table>
    </a-card>

    <!-- 按机器人分布 -->
    <a-card :bordered="false" class="section">
      <template #title>按机器人分布</template>
      <template #extra>
        <span class="hint">共 {{ byBot.length }} 台机器人</span>
      </template>
      <a-table
        :columns="botColumns"
        :data-source="byBot"
        :loading="loading"
        :pagination="false"
        :locale="{ emptyText: '所选范围内暂无机器人数据' }"
        :scroll="{ x: 720 }"
        size="small"
        :row-key="(r) => `bot-${r.bot_id}`"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'bot'">
            <span class="nowrap" :title="`机器人 #${record.bot_id}`">机器人 #{{ record.bot_id }}</span>
          </template>
          <template v-else-if="column.key === 'total'">{{ fmtInt(record.total) }}</template>
          <template v-else>{{ fmtInt(record.open) }}</template>
        </template>
      </a-table>
    </a-card>

    <!-- 盲区列表 -->
    <a-card :bordered="false" class="section">
      <template #title>盲区问题</template>
      <template #extra>
        <span class="hint">最近 {{ items.length }} 条 · 可标「已解决 / 误报」并附处理备注</span>
      </template>
      <a-table
        :columns="gapColumns"
        :data-source="items"
        :loading="loading"
        :pagination="{ pageSize: 20, showSizeChanger: true, showTotal: (t) => `共 ${t} 条` }"
        :locale="{ emptyText: '所选范围内还没有记录到知识盲区' }"
        :scroll="{ x: 1200 }"
        :row-key="gapRowKey"
        size="small"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'created_at'">
            <span class="nowrap">{{ fmtTime(record.created_at) }}</span>
          </template>
          <template v-else-if="column.key === 'bot'">
            <span class="nowrap" :title="record.bot_name || `机器人 #${record.bot_id}`">
              {{ record.bot_name || `机器人 #${record.bot_id}` }}
            </span>
          </template>
          <template v-else-if="column.key === 'question'">
            <span class="clamp" :title="record.question || ''">{{ record.question || '—' }}</span>
          </template>
          <template v-else-if="column.key === 'source'">
            <a-tag :color="sourceColor(record.source_reason)">{{ sourceText(record.source_reason) }}</a-tag>
          </template>
          <template v-else-if="column.key === 'kb_mode'">
            <a-tag :color="kbModeColor(record.kb_mode)">{{ kbModeText(record.kb_mode) }}</a-tag>
          </template>
          <template v-else-if="column.key === 'status'">
            <a-tag :color="statusColor(record.status)">{{ statusText(record.status) }}</a-tag>
          </template>
          <template v-else-if="column.key === 'note'">
            <span v-if="record.note" class="cell-sub">{{ record.note }}</span>
            <span v-else class="muted">—</span>
          </template>
          <template v-else-if="column.key === 'action'">
            <div class="row-actions">
              <a-button size="small" type="text" :loading="isBusy(record, 'resolved')" @click="markStatus(record, 'resolved')">
                已解决
              </a-button>
              <a-button size="small" type="text" :loading="isBusy(record, 'ignored')" @click="markStatus(record, 'ignored')">
                误报
              </a-button>
              <a-button size="small" type="link" @click="openEdit(record)">编辑</a-button>
            </div>
          </template>
        </template>
      </a-table>
    </a-card>

    <!-- 编辑备注弹窗 -->
    <a-modal v-model:open="editOpen" title="编辑盲区处理" width="560px" :confirm-loading="editBusy" @ok="submitEdit">
      <template v-if="editRecord">
        <a-descriptions bordered size="small" :column="1" class="edit-desc">
          <a-descriptions-item label="机器人">{{ editRecord.bot_name || `机器人 #${editRecord.bot_id}` }}</a-descriptions-item>
          <a-descriptions-item label="问题">{{ editRecord.question }}</a-descriptions-item>
          <a-descriptions-item label="来源">
            <a-tag :color="sourceColor(editRecord.source_reason)">{{ sourceText(editRecord.source_reason) }}</a-tag>
          </a-descriptions-item>
          <a-descriptions-item label="当前状态">
            <a-tag :color="statusColor(editRecord.status)">{{ statusText(editRecord.status) }}</a-tag>
          </a-descriptions-item>
        </a-descriptions>
        <div class="edit-label">处理状态</div>
        <a-radio-group v-model:value="editStatus" button-style="solid">
          <a-radio-button value="open">待处理</a-radio-button>
          <a-radio-button value="resolved">已解决</a-radio-button>
          <a-radio-button value="ignored">误报</a-radio-button>
        </a-radio-group>
        <div class="edit-label">处理备注</div>
        <a-textarea v-model:value="editNote" :maxlength="500" :rows="4" placeholder="记录怎么处理的，例如补了哪份资料、为什么忽略" />
      </template>
      <a-empty v-else description="记录已不存在，请刷新后重试" />
    </a-modal>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import {
  InfoCircleOutlined,
  QuestionCircleOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { detailText } from '@/api'
import { aiChatApi } from '@/api/aiChat'
import { botsApi } from '@/api/bots'
import { formatDateTime } from '@/utils/time'

const num = (v, fallback = 0) => {
  if (v === null || v === undefined || v === '') return fallback
  const n = Number(v)
  return Number.isFinite(n) ? n : fallback
}
const fmtInt = (v) => num(v).toLocaleString('zh-CN')
const fmtTime = (v) => formatDateTime(v, { seconds: false }) || '—'

const loading = ref(false)
const botsLoading = ref(false)
const bots = ref([])
const botId = ref(undefined)
const statusFilter = ref(undefined)
const days = ref(30)
const dayOptions = [
  { label: '近 7 天', value: 7 },
  { label: '近 30 天', value: 30 },
  { label: '近 90 天', value: 90 },
]
const statusOptions = [
  { label: '待处理', value: 'open' },
  { label: '已解决', value: 'resolved' },
  { label: '误报', value: 'ignored' },
]

const data = ref({})
const loadError = ref('')
const loadedAt = ref(null)
const busy = ref('')

const editOpen = ref(false)
const editRecord = ref(null)
const editStatus = ref('open')
const editNote = ref('')
const editBusy = ref(false)

const stats = computed(() => {
  const s = data.value?.stats
  return {
    total: num(s?.total),
    open: num(s?.open),
    resolved: num(s?.resolved),
    ignored: num(s?.ignored),
    days: num(s?.days, days.value),
  }
})

const items = computed(() =>
  (Array.isArray(data.value?.items) ? data.value.items : []).filter((r) => r && typeof r === 'object')
)

const sourceRows = computed(() => {
  const map = data.value?.stats?.by_source
  if (!map || typeof map !== 'object') return []
  return Object.entries(map).map(([reason, count]) => ({ reason, count: num(count) }))
})

const byBot = computed(() => {
  const list = data.value?.stats?.by_bot
  return Array.isArray(list) ? list.filter((r) => r && typeof r === 'object') : []
})

const loadedAtText = computed(() => formatDateTime(loadedAt.value, { seconds: true }) || '')

const sourceColumns = [
  { title: '来源', key: 'reason', width: 220 },
  { title: '记录数', key: 'count', width: 120, align: 'right' },
]
const botColumns = [
  { title: '机器人', key: 'bot', width: 260 },
  { title: '盲区总数', key: 'total', width: 120, align: 'right' },
  { title: '待处理', key: 'open', width: 120, align: 'right' },
]
const gapColumns = [
  { title: '时间', key: 'created_at', width: 150 },
  { title: '机器人', key: 'bot', width: 140 },
  { title: '问题', key: 'question', width: 260 },
  { title: '来源', key: 'source', width: 130 },
  { title: '知识模式', key: 'kb_mode', width: 110 },
  { title: '状态', key: 'status', width: 100 },
  { title: '备注', key: 'note', width: 160 },
  { title: '操作', key: 'action', width: 190, fixed: 'right' },
]

const gapRowKey = (record) => `gap-${record.id ?? `${record.created_at || ''}-${record.question || ''}`}`
const botOptionLabel = (b) =>
  b?.remark || b?.bot_name || b?.bot_appid || (b?.id !== undefined ? `机器人 #${b.id}` : '机器人')

const SOURCE_LABELS = {
  miss: '知识库未命中',
  handoff_keyword: '关键词转人工',
  handoff_ai: 'AI 判断转人工',
}
const SOURCE_COLORS = { miss: 'orange', handoff_keyword: 'gold', handoff_ai: 'purple' }
const sourceText = (s) => SOURCE_LABELS[s] || s || '—'
const sourceColor = (s) => SOURCE_COLORS[s] || 'default'

const STATUS_LABELS = { open: '待处理', resolved: '已解决', ignored: '误报' }
const STATUS_COLORS = { open: 'orange', resolved: 'green', ignored: 'default' }
const statusText = (s) => STATUS_LABELS[s] || s || '—'
const statusColor = (s) => STATUS_COLORS[s] || 'default'

const KB_MODE_LABELS = {
  off: '未启用',
  full: '全量拼接',
  retrieval: '混合检索',
  fallback_full: '检索未命中 → 全量',
  miss: '检索未命中',
}
const kbModeText = (mode) => KB_MODE_LABELS[mode] || (mode ? String(mode) : '—')
const kbModeColor = (mode) =>
  ({ retrieval: 'green', full: 'blue', fallback_full: 'gold', miss: 'orange', off: 'default' }[mode] ||
  'default')

async function loadBots() {
  botsLoading.value = true
  try {
    const resp = await botsApi.list()
    const list = resp?.data?.bots
    bots.value = Array.isArray(list) ? list.filter((b) => b && typeof b === 'object') : []
  } catch (e) {
    bots.value = []
  } finally {
    botsLoading.value = false
  }
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const params = { days: num(days.value, 30) || 30, skip: 0, limit: 200 }
    if (botId.value !== undefined && botId.value !== null && botId.value !== '') {
      params.bot_id = botId.value
    }
    if (statusFilter.value) {
      params.status = statusFilter.value
    }
    const resp = await aiChatApi.listGaps(params)
    const body = resp?.data
    data.value = {
      stats: (body && typeof body.stats === 'object' ? body.stats : {}) || {},
      total: num(body?.total),
      items: Array.isArray(body?.items) ? body.items : [],
    }
  } catch (error) {
    data.value = { stats: {}, total: 0, items: [] }
    loadError.value = detailText(error?.response?.data?.detail) || '知识盲区加载失败，请确认后端服务可用后重试'
  } finally {
    loading.value = false
    loadedAt.value = new Date()
  }
}

function refresh() {
  loadBots()
  load()
}

const isBusy = (record, action) =>
  !!record && busy.value === `${record.id}:${action}`

async function markStatus(record, status) {
  if (!record || record.id === undefined || record.id === null) return
  if (busy.value) return
  busy.value = `${record.id}:${status}`
  try {
    await aiChatApi.updateGapStatus(record.id, { status })
    message.success(status === 'resolved' ? '已标记为已解决' : '已标记为误报')
    await load()
  } catch (error) {
    message.error(detailText(error?.response?.data?.detail) || '状态更新失败，请稍后重试')
  } finally {
    busy.value = ''
  }
}

function openEdit(record) {
  if (!record) return
  editRecord.value = record
  editStatus.value = record.status || 'open'
  editNote.value = record.note || ''
  editOpen.value = true
}

async function submitEdit() {
  if (!editRecord.value) return
  if (editBusy.value) return
  editBusy.value = true
  try {
    await aiChatApi.updateGapStatus(editRecord.value.id, {
      status: editStatus.value,
      note: editNote.value || undefined,
    })
    message.success('已保存处理结果')
    editOpen.value = false
    await load()
  } catch (error) {
    message.error(detailText(error?.response?.data?.detail) || '保存失败，请稍后重试')
  } finally {
    editBusy.value = false
  }
}

onMounted(() => {
  loadBots()
  load()
})
</script>

<style scoped>
.gap-radar {
  max-width: 1320px;
}
.section {
  margin-bottom: 16px;
  border-radius: 16px;
}
.section-gap {
  margin-bottom: 16px;
  border-radius: 12px;
}
.filter-card :deep(.ant-card-body) {
  padding: 14px 18px;
}
.filter-row {
  display: flex;
  align-items: center;
  gap: 12px 18px;
  flex-wrap: wrap;
}
.filter-item {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.filter-label {
  font-size: 13px;
  color: var(--brand-text-secondary);
  white-space: nowrap;
}
.filter-spacer {
  flex: 1;
}
.hint {
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.muted {
  color: var(--brand-text-secondary);
}
.metric-row {
  margin-bottom: 0;
}
.metric-col {
  margin-bottom: 12px;
}
.metric-card {
  border-radius: 16px;
  height: 100%;
}
.metric-card :deep(.ant-card-body) {
  padding: 16px 18px;
  height: 100%;
  display: flex;
  flex-direction: column;
}
.metric-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.metric-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--brand-text-secondary);
}
.metric-info {
  font-size: 13px;
  color: var(--brand-text-tertiary);
  cursor: help;
}
.metric-value {
  margin-top: 8px;
  font-size: 27px;
  font-weight: 800;
  letter-spacing: -0.03em;
  line-height: 1.2;
  color: var(--brand-text);
  font-variant-numeric: tabular-nums;
}
.metric-value.is-empty {
  font-size: 20px;
  letter-spacing: 0;
  color: var(--brand-text-tertiary);
  padding: 4px 0 3px;
}
.metric-sub {
  margin-top: 8px;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--brand-text-secondary);
}
.report-note {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 2px 2px 16px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--brand-text-secondary);
}
.report-note :deep(.anticon) {
  margin-top: 3px;
  color: #146bff;
  flex-shrink: 0;
}
.nowrap {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.clamp {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
  line-height: 1.6;
}
.cell-sub {
  margin-top: 2px;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--brand-text-tertiary);
}
.row-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  flex-wrap: wrap;
}
.row-actions :deep(.ant-btn) {
  padding-inline: 5px;
}
.gap-radar :deep(.ant-table-thead > tr > th) {
  white-space: nowrap;
}
.gap-radar :deep(.ant-table-tbody > tr > td) {
  vertical-align: top;
}
.edit-desc {
  margin-bottom: 12px;
}
.edit-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--brand-text-secondary);
  margin: 10px 0 6px;
}
</style>
