<template>
  <div class="ai-audit">
    <PageHeader
      title="AI 内容审计"
      subtitle="机器人到底和用户说了什么：提问、回复全文、风险判定，流式调用同样留痕"
    >
      <template #extra>
        <a-button :loading="loading" @click="load">刷新</a-button>
      </template>
    </PageHeader>

    <a-row :gutter="16" class="stat-row">
      <a-col :xs="12" :md="6">
        <a-card :bordered="false" class="stat-card">
          <a-statistic title="对话总数" :value="stats.total" />
        </a-card>
      </a-col>
      <a-col :xs="12" :md="6">
        <a-card :bordered="false" class="stat-card">
          <a-statistic title="正常" :value="stats.none" :value-style="{ color: '#10b981' }" />
        </a-card>
      </a-col>
      <a-col :xs="12" :md="6">
        <a-card :bordered="false" class="stat-card">
          <a-statistic title="命中替换" :value="stats.warn" :value-style="{ color: '#f59e0b' }" />
        </a-card>
      </a-col>
      <a-col :xs="12" :md="6">
        <a-card :bordered="false" class="stat-card">
          <a-statistic title="已拦截" :value="stats.blocked" :value-style="{ color: '#ef4444' }" />
        </a-card>
      </a-col>
    </a-row>

    <a-card :bordered="false" class="section">
      <a-space wrap class="mb">
        <a-radio-group v-model:value="risk" button-style="solid" @change="reload">
          <a-radio-button value="">全部</a-radio-button>
          <a-radio-button value="none">正常</a-radio-button>
          <a-radio-button value="warn">已替换</a-radio-button>
          <a-radio-button value="blocked">已拦截</a-radio-button>
        </a-radio-group>
        <a-input-search
          v-model:value="keyword"
          placeholder="搜提问或回复内容"
          style="width: 260px"
          allow-clear
          @search="reload"
        />
        <a-input-number
          v-model:value="botId"
          :min="1"
          placeholder="机器人 ID"
          style="width: 140px"
        />
        <a-button @click="reload">查询</a-button>
      </a-space>

      <a-table
        :columns="columns"
        :data-source="items"
        :loading="loading"
        row-key="id"
        size="small"
        :expand-column-width="40"
        :pagination="pagination"
        :scroll="{ x: 1150 }"
        @change="onTableChange"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'created_at'">
            <span class="nowrap">{{ formatTime(record.created_at) }}</span>
          </template>
          <template v-else-if="column.key === 'bot'">
            <!-- 定宽 + 省略：名称长了只截断，不能把一列压成竖排单字 -->
            <div class="nowrap" :title="`${record.bot_name || ''} #${record.bot_id}`">
              {{ record.bot_name || '—' }}
            </div>
            <div class="muted nowrap">#{{ record.bot_id }}</div>
          </template>
          <template v-else-if="column.key === 'user'">
            <div class="nowrap" :title="record.username">{{ record.username || '—' }}</div>
            <div class="muted">{{ record.scene === 'group' ? '群聊' : '私聊' }}</div>
          </template>
          <template v-else-if="column.key === 'question'">
            <span class="clamp" :title="record.question || ''">{{ record.question || '—' }}</span>
          </template>
          <template v-else-if="column.key === 'answer'">
            <span class="clamp" :title="record.answer || ''">{{ record.answer || '—' }}</span>
          </template>
          <template v-else-if="column.key === 'risk'">
            <a-tag :color="riskColor(record.risk_level)">{{ riskLabel(record.risk_level) }}</a-tag>
            <a-tooltip v-if="record.risk_reason" :title="record.risk_reason">
              <InfoCircleOutlined class="risk-info" />
            </a-tooltip>
          </template>
          <template v-else-if="column.key === 'kind'">
            <a-tag v-if="record.streamed" color="blue">流式</a-tag>
            <a-tag v-else>一次性</a-tag>
            <a-tag v-if="!record.ok" color="red">失败</a-tag>
          </template>
          <template v-else-if="column.key === 'cost'">
            {{ record.cost_tokens }}
          </template>
        </template>

        <template #expandedRowRender="{ record }">
          <div class="detail">
            <div class="detail-block">
              <div class="detail-label">用户提问</div>
              <pre class="detail-text">{{ record.question || '（空）' }}</pre>
            </div>
            <div class="detail-block">
              <div class="detail-label">
                AI 回复<span v-if="record.streamed" class="muted">（流式输出，以下是实际发出的全文）</span>
              </div>
              <pre class="detail-text">{{ record.answer || '（空）' }}</pre>
            </div>
            <a-descriptions size="small" :column="3" bordered>
              <a-descriptions-item label="风险判定">
                {{ riskLabel(record.risk_level) }}
              </a-descriptions-item>
              <a-descriptions-item label="判定依据">
                {{ record.risk_reason || '—' }}
              </a-descriptions-item>
              <a-descriptions-item label="asker">
                {{ record.asker || '—' }}
              </a-descriptions-item>
              <a-descriptions-item label="输入 token">{{ record.tokens_in }}</a-descriptions-item>
              <a-descriptions-item label="输出 token">{{ record.tokens_out }}</a-descriptions-item>
              <a-descriptions-item label="折合消耗">{{ record.cost_tokens }}</a-descriptions-item>
            </a-descriptions>
            <div v-if="record.error" class="err">错误：{{ record.error }}</div>
          </div>
        </template>
      </a-table>
    </a-card>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { formatServerTime } from '@/utils/time'
import { message } from 'ant-design-vue'
import { InfoCircleOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { parseServerTime } from '@/utils/time'
import { aiChatApi } from '@/api/aiChat'

const loading = ref(false)
const items = ref([])
const risk = ref('')
const keyword = ref('')
const botId = ref(null)
const page = ref(1)
const pageSize = 20
const total = ref(0)

const stats = reactive({ total: 0, none: 0, warn: 0, blocked: 0 })

// 列宽给足关键列（时间、机器人、用户），把剩下的空间留给「回复」。
// 之前不写死列宽，实际布局是 auto：中文能任意断行，「机器人」的最小宽度就只有一个字，
// 浏览器于是把它压成竖排单字、把宽度全给最长的那列「回复」——这就是那张表难看的原因。
// 现在配合固定布局（见样式里的 table-layout），这些宽度才是真的。
const columns = [
  { title: '时间', key: 'created_at', width: 140 },
  { title: '机器人', key: 'bot', width: 150 },
  { title: '用户', key: 'user', width: 108 },
  { title: '提问', key: 'question', width: 196 },
  { title: '回复', key: 'answer', width: 280 },
  { title: '风险', key: 'risk', width: 80 },
  { title: '来源', key: 'kind', width: 100 },
  { title: '消耗', key: 'cost', width: 56, align: 'right' },
]

const pagination = reactive({
  current: 1,
  pageSize,
  total: 0,
  showSizeChanger: false,
  showTotal: (t) => `共 ${t} 条`,
})

const riskLabel = (v) =>
  ({ none: '正常', warn: '已替换', blocked: '已拦截' }[v] || v || '正常')
const riskColor = (v) => ({ none: 'green', warn: 'orange', blocked: 'red' }[v] || 'default')

function formatTime(value) {
  if (!value) return ''
  // 后端存 UTC 且不带时区标记，必须按 UTC 解析再转本地，否则差 8 小时
  const d = parseServerTime(value)
  if (!d || Number.isNaN(d.getTime())) return String(value)
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

async function load() {
  loading.value = true
  try {
    const params = { skip: (page.value - 1) * pageSize, limit: pageSize }
    if (risk.value) params.risk = risk.value
    if (keyword.value) params.q = keyword.value
    if (botId.value) params.bot_id = botId.value

    const { data } = await aiChatApi.adminConversations(params)
    items.value = data.items || []
    total.value = data.total || 0
    pagination.total = data.total || 0
    Object.assign(stats, data.stats || {})
  } finally {
    loading.value = false
  }
}

function reload() {
  page.value = 1
  pagination.current = 1
  load()
}

function onTableChange(pag) {
  page.value = pag.current
  pagination.current = pag.current
  load()
}

onMounted(load)
</script>

<style scoped>
.ai-audit {
  max-width: 1400px;
}
.stat-row {
  margin-bottom: 16px;
}
.stat-card {
  border-radius: 16px;
  height: 100%;
}
.section {
  border-radius: 16px;
}
.mb {
  margin-bottom: 12px;
}
.muted {
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.nowrap {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 提问 / 回复：最多两行，超了就省略；完整内容看 hover 提示或展开行 */
.clamp {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
  line-height: 1.6;
}
/* 定宽布局：让下面声明的 width 真正生效。
   a-table 的 table-layout 属性在 ant-design-vue 4 里声明了却没往下传，
   不给这条 CSS 就会退回 auto —— 长文本列（回复）把「机器人」挤成竖排单字。 */
.ai-audit :deep(.ant-table table) {
  table-layout: fixed;
}
/* 单元格顶对齐：机器人和用户是两行，居中对齐会跟右边的大段正文错位 */
.ai-audit :deep(.ant-table-thead > tr > th) {
  white-space: nowrap;
}
.ai-audit :deep(.ant-table-tbody > tr > td) {
  vertical-align: top;
  padding-top: 10px;
  padding-bottom: 10px;
}
.risk-info {
  margin-left: 4px;
  color: var(--brand-text-secondary);
  cursor: help;
}
.detail {
  padding: 4px 0 8px;
}
.detail-block {
  margin-bottom: 12px;
}
.detail-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--brand-text-secondary);
  margin-bottom: 4px;
}
.detail-text {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f6f8fb;
  border: 1px solid #edf1f7;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 13px;
  line-height: 1.65;
  max-height: 320px;
  overflow: auto;
}
.err {
  margin-top: 8px;
  font-size: 12px;
  color: #ef4444;
}
</style>
