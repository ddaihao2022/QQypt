<template>
  <div>
    <PageHeader
      title="发送日志"
      subtitle="每次机器人往 QQ 发消息都会留一条记录：发到哪、发了什么、成功还是失败、失败原因是什么"
    >
      <template #extra>
        <a-select
          v-model:value="botId"
          style="width: 240px"
          placeholder="选择机器人"
          :options="botOptions"
          @change="onBotChange"
        />
        <a-button :disabled="!botId" :loading="loading" @click="load">刷新</a-button>
      </template>
    </PageHeader>

    <a-empty v-if="!botId" description="先选一个机器人" />

    <template v-else>
      <a-row :gutter="[16, 16]" style="margin-bottom: 16px">
        <a-col :xs="12" :md="8">
          <a-card size="small">
            <a-statistic title="总发送" :value="stats.total" />
          </a-card>
        </a-col>
        <a-col :xs="12" :md="8">
          <a-card size="small">
            <a-statistic title="成功" :value="stats.success" :value-style="{ color: '#30d158' }" />
          </a-card>
        </a-col>
        <a-col :xs="12" :md="8">
          <a-card size="small">
            <a-statistic title="失败" :value="stats.failed" :value-style="{ color: '#ff3b30' }" />
          </a-card>
        </a-col>
      </a-row>

      <a-space style="margin-bottom: 12px" wrap>
        <a-radio-group v-model:value="filters.status" button-style="solid" @change="reload">
          <a-radio-button value="">全部</a-radio-button>
          <a-radio-button value="success">成功</a-radio-button>
          <a-radio-button value="failed">失败</a-radio-button>
        </a-radio-group>
        <a-select
          v-model:value="filters.scene"
          style="width: 140px"
          :options="sceneOptions"
          @change="reload"
        />
      </a-space>

      <a-table
        :columns="columns"
        :data-source="rows"
        :loading="loading"
        row-key="id"
        size="middle"
        :pagination="{
          current: page,
          pageSize,
          total: stats.total,
          showSizeChanger: true,
          pageSizeOptions: ['10', '20', '50', '100'],
          showTotal: (t) => `共 ${t} 条`,
        }"
        @change="onTableChange"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'time'">
            {{ formatTime(record.created_at) }}
          </template>
          <template v-else-if="column.key === 'target'">
            <div>{{ sceneLabel(record.scene) }}</div>
            <div class="mono muted">{{ shortId(record.target) }}</div>
          </template>
          <template v-else-if="column.key === 'kind'">
            <a-tag>{{ kindLabel(record.kind) }}</a-tag>
            <div class="muted">msg_type {{ record.msg_type }}</div>
          </template>
          <template v-else-if="column.key === 'content'">
            <div class="content">{{ record.content || '-' }}</div>
          </template>
          <template v-else-if="column.key === 'mode'">
            <a-tag :color="record.passive ? 'blue' : 'orange'">
              {{ record.passive ? '被动回复' : '主动推送' }}
            </a-tag>
            <div v-if="record.msg_seq" class="muted">seq {{ record.msg_seq }}</div>
          </template>
          <template v-else-if="column.key === 'status'">
            <a-badge
              :status="record.status === 'success' ? 'success' : 'error'"
              :text="record.status === 'success' ? '成功' : '失败'"
            />
            <div v-if="record.error_code" class="mono muted">错误码 {{ record.error_code }}</div>
          </template>
          <template v-else-if="column.key === 'latency'">
            <span :class="{ slow: (record.latency_ms || 0) > 3000 }">
              {{ record.latency_ms ?? '-' }} ms
            </span>
          </template>
          <template v-else-if="column.key === 'msgId'">
            <span class="mono muted">{{ shortId(record.qq_msg_id) || '-' }}</span>
          </template>
        </template>

        <template #expandedRowRender="{ record }">
          <div class="detail">
            <div v-if="record.error" class="err">
              <strong>错误：</strong>{{ record.error }}
            </div>
            <div><strong>完整内容：</strong>{{ record.content || '（空）' }}</div>
            <div><strong>目标 openid：</strong><span class="mono">{{ record.target || '-' }}</span></div>
            <div><strong>QQ 消息 ID：</strong><span class="mono">{{ record.qq_msg_id || '-' }}</span></div>
          </div>
        </template>
      </a-table>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { formatServerTime } from '@/utils/time'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { opsApi } from '@/api/ops'

const bots = ref([])
const botId = ref(null)
const loading = ref(false)
const rows = ref([])
const page = ref(1)
const pageSize = ref(20)

const stats = reactive({ total: 0, success: 0, failed: 0 })
const filters = reactive({ status: '', scene: undefined })

const columns = [
  { title: '时间', key: 'time', width: 165 },
  { title: '场景 / 目标', key: 'target', width: 170 },
  { title: '类型', key: 'kind', width: 110 },
  { title: '内容', key: 'content' },
  { title: '方式', key: 'mode', width: 120 },
  { title: '状态', key: 'status', width: 130 },
  { title: '耗时', key: 'latency', width: 90 },
  { title: 'QQ 消息 ID', key: 'msgId', width: 140 },
]

const sceneOptions = [
  { label: '全部场景', value: '' },
  { label: '群聊', value: 'group' },
  { label: '单聊', value: 'c2c' },
  { label: '频道', value: 'channel' },
]

const botOptions = computed(() =>
  bots.value.map((b) => ({ label: `${b.name || b.appid}（${b.appid}）`, value: b.id })),
)

const sceneLabel = (s) => ({ group: '群聊', c2c: '单聊', channel: '频道' }[s] || s)
const kindLabel = (k) =>
  ({ text: '文本', markdown: 'Markdown', card: '卡片', ark: 'ARK', media: '富媒体' }[k] || k)
const formatTime = (v) => formatServerTime(v)
const shortId = (v) => (v ? String(v).slice(0, 12) + (String(v).length > 12 ? '…' : '') : '')

const loadBots = async () => {
  try {
    const res = await botsApi.list({ limit: 100 })
    bots.value = res.data?.bots || []
    const saved = Number(localStorage.getItem('ypt.currentBotId') || 0)
    const hit = bots.value.find((b) => b.id === saved)
    botId.value = (hit || bots.value[0])?.id || null
    if (botId.value) await load()
  } catch (e) {
    /* ignore */
  }
}

const onBotChange = () => {
  if (botId.value) localStorage.setItem('ypt.currentBotId', String(botId.value))
  page.value = 1
  load()
}

const reload = () => {
  page.value = 1
  load()
}

const load = async () => {
  if (!botId.value) return
  loading.value = true
  try {
    const res = await opsApi.sendLogs({
      bot_id: botId.value,
      status: filters.status || undefined,
      scene: filters.scene || undefined,
      skip: (page.value - 1) * pageSize.value,
      limit: pageSize.value,
    })
    const data = res.data || {}
    rows.value = data.items || []
    stats.total = data.total || 0
    stats.success = data.success || 0
    stats.failed = data.failed || 0
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const onTableChange = (pagination) => {
  page.value = pagination.current
  pageSize.value = pagination.pageSize
  load()
}

onMounted(loadBots)
</script>

<style scoped>
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}
.content {
  max-width: 420px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.slow {
  color: #ff9f0a;
}
.detail {
  font-size: 12.5px;
  line-height: 1.9;
  color: var(--apple-text-secondary);
  word-break: break-all;
}
.err {
  color: #ff3b30;
  margin-bottom: 4px;
}
</style>
