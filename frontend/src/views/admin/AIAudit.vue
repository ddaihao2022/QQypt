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
        :pagination="pagination"
        :scroll="{ x: 1200 }"
        @change="onTableChange"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'created_at'">
            {{ formatTime(record.created_at) }}
          </template>
          <template v-else-if="column.key === 'bot'">
            <div>{{ record.bot_name }}</div>
            <div class="muted">#{{ record.bot_id }}</div>
          </template>
          <template v-else-if="column.key === 'user'">
            <div>{{ record.username }}</div>
            <div class="muted">{{ record.scene === 'group' ? '群聊' : '私聊' }}</div>
          </template>
          <template v-else-if="column.key === 'question'">
            <span class="ellipsis">{{ record.question || '—' }}</span>
          </template>
          <template v-else-if="column.key === 'answer'">
            <span class="ellipsis">{{ record.answer || '—' }}</span>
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

const columns = [
  { title: '时间', key: 'created_at', width: 150 },
  { title: '机器人', key: 'bot', width: 150 },
  { title: '用户', key: 'user', width: 120 },
  { title: '提问', key: 'question', width: 220 },
  { title: '回复', key: 'answer', width: 260 },
  { title: '风险', key: 'risk', width: 110 },
  { title: '来源', key: 'kind', width: 140 },
  { title: '消耗', key: 'cost', width: 90 },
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
.ellipsis {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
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
