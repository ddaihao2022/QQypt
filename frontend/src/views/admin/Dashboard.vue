<template>
  <div>
    <PageHeader
      title="平台概览"
      subtitle="全站用户、机器人、插件与事件的汇总，含最近 7 天的消息量与事件分布"
    >
      <template #extra>
        <a-button :loading="loading" @click="load">刷新</a-button>
      </template>
    </PageHeader>

    <a-spin :spinning="loading">
      <a-row :gutter="[16, 16]">
        <a-col :xs="24" :sm="12" :lg="6">
          <a-card size="small">
            <a-statistic title="用户总数" :value="d.users.total">
              <template #prefix><UserOutlined /></template>
            </a-statistic>
            <div class="sub">
              今日新增 <b>{{ d.users.new_today }}</b> · 启用 {{ d.users.active }}
            </div>
          </a-card>
        </a-col>

        <a-col :xs="24" :sm="12" :lg="6">
          <a-card size="small">
            <a-statistic title="机器人总数" :value="d.bots.total">
              <template #prefix><RobotOutlined /></template>
            </a-statistic>
            <div class="sub">
              启用 {{ d.bots.active }} · WS {{ d.bots.websocket }} · 回调已验证
              {{ d.bots.callback_verified }}
            </div>
          </a-card>
        </a-col>

        <a-col :xs="24" :sm="12" :lg="6">
          <a-card size="small">
            <a-statistic title="插件" :value="d.plugins.total">
              <template #prefix><AppstoreOutlined /></template>
            </a-statistic>
            <div class="sub">
              已上架 {{ d.plugins.online }} ·
              <a @click="$router.push('/admin/plugins')">
                待审核 {{ d.plugins.pending }}
              </a>
              · 装机 {{ d.plugins.installs }}
            </div>
          </a-card>
        </a-col>

        <a-col :xs="24" :sm="12" :lg="6">
          <a-card size="small">
            <a-statistic title="今日事件" :value="d.events.today">
              <template #prefix><ThunderboltOutlined /></template>
            </a-statistic>
            <div class="sub">
              失败 <b :class="{ bad: d.events.failed_today > 0 }">{{ d.events.failed_today }}</b>
            </div>
          </a-card>
        </a-col>
      </a-row>

      <a-row :gutter="[16, 16]" style="margin-top: 16px">
        <a-col :xs="24" :lg="14">
          <a-card size="small" title="近 7 天消息量">
            <v-chart v-if="hasTrend" class="chart" :option="trendOption" autoresize />
            <a-empty v-else description="还没有消息记录" />
          </a-card>
        </a-col>

        <a-col :xs="24" :lg="10">
          <a-card size="small" title="近 7 天事件分布（Top 10）">
            <v-chart v-if="hasDist" class="chart" :option="distOption" autoresize />
            <a-empty v-else description="还没有事件" />
          </a-card>
        </a-col>
      </a-row>

      <a-card size="small" title="最近事件" style="margin-top: 16px">
        <a-table
          :columns="columns"
          :data-source="d.recent_events"
          row-key="id"
          size="small"
          :pagination="false"
          :locale="{ emptyText: '还没有事件' }"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'status'">
              <a-tag :color="statusColor(record.status)">{{ record.status }}</a-tag>
            </template>
            <template v-else-if="column.key === 'event'">
              <div>{{ record.event_type }}</div>
              <div class="muted">{{ record.bot_appid }}</div>
            </template>
            <template v-else-if="column.key === 'content'">
              {{ record.content || '-' }}
            </template>
            <template v-else-if="column.key === 'reply'">
              <span v-if="record.reply_summary">{{ record.reply_summary }}</span>
              <span v-else-if="record.error" class="bad">{{ record.error }}</span>
              <span v-else class="muted">-</span>
            </template>
            <template v-else-if="column.key === 'time'">
              {{ formatTime(record.created_at) }}
            </template>
          </template>
        </a-table>
      </a-card>
    </a-spin>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { formatServerTime } from '@/utils/time'
import { AppstoreOutlined, RobotOutlined, ThunderboltOutlined, UserOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import VChart from 'vue-echarts'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart, LineChart } from 'echarts/charts'
import {
  GridComponent,
  LegendComponent,
  TooltipComponent,
} from 'echarts/components'
import { adminApi } from '@/api/admin'

use([CanvasRenderer, LineChart, BarChart, GridComponent, TooltipComponent, LegendComponent])

const loading = ref(false)
const d = ref({
  users: { total: 0, new_today: 0, active: 0 },
  bots: { total: 0, active: 0, websocket: 0, callback_verified: 0 },
  plugins: { total: 0, pending: 0, online: 0, installs: 0 },
  events: { today: 0, failed_today: 0 },
  message_trend: [],
  event_distribution: [],
  recent_events: [],
})

const columns = [
  { title: '事件', key: 'event', width: 240 },
  { title: '内容', key: 'content', width: 240 },
  { title: '状态', key: 'status', width: 100 },
  { title: '回复 / 错误', key: 'reply' },
  { title: '时间', key: 'time', width: 170 },
]

const hasTrend = computed(() => (d.value.message_trend || []).length > 0)
const hasDist = computed(() => (d.value.event_distribution || []).length > 0)

const trendOption = computed(() => {
  const rows = d.value.message_trend || []
  return {
    tooltip: { trigger: 'axis' },
    legend: { data: ['收到', '发出'], right: 0 },
    grid: { left: 40, right: 16, top: 40, bottom: 30 },
    xAxis: { type: 'category', data: rows.map((r) => r.day.slice(5)) },
    yAxis: { type: 'value', minInterval: 1 },
    series: [
      {
        name: '收到',
        type: 'line',
        smooth: true,
        data: rows.map((r) => r.received),
        itemStyle: { color: '#1677ff' },
      },
      {
        name: '发出',
        type: 'line',
        smooth: true,
        data: rows.map((r) => r.sent),
        itemStyle: { color: '#52c41a' },
      },
    ],
  }
})

const distOption = computed(() => {
  const rows = [...(d.value.event_distribution || [])].reverse()
  return {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { left: 8, right: 24, top: 16, bottom: 8, containLabel: true },
    xAxis: { type: 'value', minInterval: 1 },
    yAxis: {
      type: 'category',
      data: rows.map((r) => r.event_type),
      axisLabel: { fontSize: 11 },
    },
    series: [
      {
        type: 'bar',
        data: rows.map((r) => r.count),
        itemStyle: { color: '#1677ff', borderRadius: [0, 4, 4, 0] },
        barMaxWidth: 16,
      },
    ],
  }
})

const statusColor = (s) =>
  ({ processed: 'green', failed: 'red', blocked: 'orange', skipped: 'default', received: 'blue' }[s] ||
  'default')

const formatTime = (v) => formatServerTime(v)

const load = async () => {
  loading.value = true
  try {
    const res = await adminApi.dashboard()
    d.value = { ...d.value, ...res.data }
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.sub {
  margin-top: 6px;
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.bad {
  color: #ff4d4f;
}
.chart {
  height: 280px;
}
</style>
