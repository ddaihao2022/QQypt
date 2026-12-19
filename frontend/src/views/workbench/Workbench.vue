<template>
  <div class="workbench">
    <PageHeader title="工作台" subtitle="今天的收发、机器人在线情况和最近的流量走势，一屏看完">
      <template #extra>
        <a-space>
          <a-button :loading="loading" @click="load">刷新</a-button>
          <a-button type="primary" @click="go('/bots/add')">
            <PlusOutlined /> 添加机器人
          </a-button>
        </a-space>
      </template>
    </PageHeader>

    <a-spin :spinning="loading">
      <!-- 顶部概览 -->
      <div class="hero">
        <div class="hero-main">
          <div class="hero-eyebrow">工作台概览</div>
          <h2 class="hero-title">欢迎回来，{{ data.username || '朋友' }}</h2>
          <p class="hero-desc">{{ data.hint }}</p>
          <div class="hero-chips">
            <span class="chip" :class="{ warn: !data.counts.online_bots }">
              机器人在线 {{ data.counts.online_bots }} / {{ data.counts.bots }}
            </span>
            <span class="chip">今日收发 {{ data.counts.today_messages }}</span>
            <span class="chip">账户共享额度 {{ data.counts.account_quota || 0 }} 条</span>
            <span class="chip">
              账号邮箱{{ data.email_verified ? '已验证' : '未验证' }}
            </span>
          </div>
        </div>
        <div class="hero-badge">
          <RobotOutlined />
        </div>
      </div>

      <!-- 四张主卡 -->
      <a-row :gutter="[16, 16]" class="kpi-row">
        <a-col v-for="card in cards" :key="card.key" :xs="12" :md="6">
          <div class="kpi" :class="card.tone" @click="go(card.to)">
            <div class="kpi-head">
              <span class="kpi-label">{{ card.label }}</span>
              <component :is="card.icon" class="kpi-icon" />
            </div>
            <div class="kpi-value">{{ card.value }}</div>
            <div class="kpi-foot">{{ card.foot }} <span class="arrow">→</span></div>
          </div>
        </a-col>
      </a-row>

      <!-- 细指标 -->
      <div class="tiles">
        <div v-for="tile in tiles" :key="tile.label" class="tile">
          <div class="tile-label">{{ tile.label }}</div>
          <div class="tile-value" :class="tile.tone">{{ tile.value }}</div>
          <div class="tile-extra">{{ tile.extra }}</div>
        </div>
      </div>

      <!-- 趋势 + 机器人状态 -->
      <a-row :gutter="[16, 16]" class="mid-row">
        <a-col :xs="24" :lg="16">
          <div class="panel">
            <div class="panel-head">
              <span class="panel-title">近 7 天消息趋势</span>
              <span class="legend">
                <i class="dot recv" /> 接收
                <i class="dot send" /> 发送
              </span>
            </div>
            <div class="chart-wrap">
              <VChart v-if="hasTraffic" class="chart" :option="chartOption" autoresize />
              <div v-else class="chart-empty">
                <LineChartOutlined />
                <p>最近 7 天还没有消息往来</p>
                <span>绑定机器人后，在群里 @ 它一句试试</span>
              </div>
            </div>
          </div>
        </a-col>
        <a-col :xs="24" :lg="8">
          <div class="panel bot-panel">
            <div class="panel-head">
              <span class="panel-title">机器人状态</span>
              <router-link to="/bots" class="panel-link">全部</router-link>
            </div>
            <div v-if="!data.bots.length" class="empty">
              还没有机器人
              <a @click="go('/bots/add')">去绑定 →</a>
            </div>
            <div v-for="bot in data.bots" :key="bot.id" class="bot-row" @click="go(`/bots/${bot.id}`)">
              <div class="bot-dot" :class="{ on: bot.online }" />
              <div class="bot-info">
                <div class="bot-name">
                  {{ bot.name }}
                  <a-tag :color="bot.transport === 'websocket' ? 'blue' : 'green'" class="bot-tag">
                    {{ bot.transport === 'websocket' ? 'WS' : 'Webhook' }}
                  </a-tag>
                </div>
                <div class="bot-meta">
                  收 {{ bot.today_received }} · 发 {{ bot.today_sent }}
                  <span v-if="bot.last_event_at"> · {{ shortTime(bot.last_event_at) }}</span>
                </div>
              </div>
              <div class="bot-side">
                <span class="state" :class="bot.online ? 'on' : 'off'">
                  {{ bot.online ? '在线' : '离线' }}
                </span>
                <span class="quota-text">配额 {{ bot.quota_used }}/{{ bot.quota || '不限' }}</span>
              </div>
            </div>
          </div>
        </a-col>
      </a-row>

      <!-- 快捷操作 -->
      <div class="panel quick">
        <div class="panel-head">
          <span class="panel-title">快捷操作</span>
        </div>
        <div class="quick-grid">
          <button v-for="item in quickActions" :key="item.label" class="quick-item" @click="go(item.to)">
            <component :is="item.icon" class="quick-icon" />
            <span>{{ item.label }}</span>
          </button>
        </div>
      </div>
    </a-spin>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { formatServerTime } from '@/utils/time'
import { useRouter } from 'vue-router'
import {
  ApiOutlined,
  AppstoreOutlined,
  BarsOutlined,
  CommentOutlined,
  HistoryOutlined,
  LineChartOutlined,
  MessageOutlined,
  PlusOutlined,
  RobotOutlined,
  WalletOutlined,
} from '@ant-design/icons-vue'
import VChart from 'vue-echarts'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import PageHeader from '@/components/PageHeader.vue'
import { parseServerTime } from '@/utils/time'
import { workbenchApi } from '@/api/workbench'

use([CanvasRenderer, LineChart, GridComponent, TooltipComponent, LegendComponent])

const router = useRouter()
const loading = ref(false)
const data = ref({
  username: '',
  role: 'user',
  email_verified: false,
  counts: {
    bots: 0,
    online_bots: 0,
    keywords: 0,
    api_rules: 0,
    plugins: 0,
    today_received: 0,
    today_sent: 0,
    today_messages: 0,
    week_messages: 0,
    quota: 0,
    quota_used: 0,
    // 账户共享额度（账户下所有机器人共用）；后端未提供时按 0 显示
    account_quota: 0,
    account_quota_used: 0,
    failed_today: 0,
    quota_alerts: 0,
  },
  series: [],
  bots: [],
  hint: '',
})

const go = (to) => router.push(to)

const load = async () => {
  loading.value = true
  try {
    const { data: res } = await workbenchApi.summary()
    if (res) data.value = res
  } catch (e) {
    /* 拦截器统一提示 */
  } finally {
    loading.value = false
  }
}

const cards = computed(() => [
  {
    key: 'bots',
    label: '我的机器人',
    value: data.value.counts.bots,
    foot: '管理机器人',
    icon: RobotOutlined,
    to: '/bots',
    tone: 'tone-blue',
  },
  {
    key: 'keywords',
    label: '快捷回复',
    value: data.value.counts.keywords,
    foot: '配置自动回复',
    icon: CommentOutlined,
    to: '/keywords',
    tone: 'tone-green',
  },
  {
    key: 'rules',
    label: '自定义 API',
    value: data.value.counts.api_rules,
    foot: '管理接口规则',
    icon: ApiOutlined,
    to: '/custom-api/rules',
    tone: 'tone-cyan',
  },
  {
    key: 'plugins',
    label: '已安装插件',
    value: data.value.counts.plugins,
    foot: '查看插件中心',
    icon: AppstoreOutlined,
    to: '/plugins/mine',
    tone: 'tone-amber',
  },
])

const tiles = computed(() => {
  const c = data.value.counts
  const quotaText = c.quota ? `${c.quota_used} / ${c.quota}` : '不限'
  return [
    { label: '今日消息', value: c.today_messages, extra: '收 + 发', tone: '' },
    { label: '今日接收', value: c.today_received, extra: 'QQ 推到平台', tone: '' },
    { label: '今日发送', value: c.today_sent, extra: '平台回给用户', tone: '' },
    { label: '7 日消息', value: c.week_messages, extra: '含今天', tone: '' },
    {
      label: '在线机器人',
      value: `${c.online_bots} / ${c.bots}`,
      extra: c.online_bots ? '链路正常' : '暂无在线',
      tone: c.online_bots ? 'ok' : 'warn',
    },
    { label: '配额使用', value: quotaText, extra: '累计收发', tone: '' },
    {
      label: '账户共享额度',
      value: Number(c.account_quota) || 0,
      extra: c.account_quota_used
        ? `已用 ${c.account_quota_used} 条 · 机器人通用`
        : '所有机器人通用',
      tone: '',
    },
    {
      label: '异常事件',
      value: c.failed_today,
      extra: '今天处理失败',
      tone: c.failed_today ? 'bad' : '',
    },
    {
      label: '配额预警',
      value: c.quota_alerts,
      extra: '≥90% 或已用尽',
      tone: c.quota_alerts ? 'warn' : '',
    },
  ]
})

const quickActions = [
  { label: '添加机器人', to: '/bots/add', icon: PlusOutlined },
  { label: '管理机器人', to: '/bots', icon: RobotOutlined },
  { label: '快捷回复', to: '/keywords', icon: MessageOutlined },
  { label: '插件市场', to: '/plugins', icon: AppstoreOutlined },
  { label: '数据记录', to: '/ops/send-logs', icon: BarsOutlined },
  { label: '钱包充值', to: '/billing', icon: WalletOutlined },
  { label: '会话', to: '/chat', icon: HistoryOutlined },
]

const hasTraffic = computed(() =>
  data.value.series.some((d) => (d.received || 0) + (d.sent || 0) > 0)
)

const chartOption = computed(() => {
  const days = data.value.series.map((d) => d.day.slice(5))
  return {
    grid: { left: 36, right: 16, top: 18, bottom: 28 },
    tooltip: { trigger: 'axis' },
    legend: { show: false },
    xAxis: {
      type: 'category',
      data: days,
      boundaryGap: false,
      axisLine: { lineStyle: { color: '#e3e8f0' } },
      axisLabel: { color: '#8a93a3', fontSize: 11 },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      axisLabel: { color: '#8a93a3', fontSize: 11 },
      splitLine: { lineStyle: { color: '#f1f4f9' } },
    },
    series: [
      {
        name: '接收',
        type: 'line',
        smooth: true,
        symbolSize: 6,
        data: data.value.series.map((d) => d.received),
        lineStyle: { width: 2.4, color: '#146bff' },
        itemStyle: { color: '#146bff' },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(20,107,255,0.22)' },
              { offset: 1, color: 'rgba(20,107,255,0.02)' },
            ],
          },
        },
      },
      {
        name: '发送',
        type: 'line',
        smooth: true,
        symbolSize: 6,
        data: data.value.series.map((d) => d.sent),
        lineStyle: { width: 2.4, color: '#12b981' },
        itemStyle: { color: '#12b981' },
      },
    ],
  }
})

const shortTime = (value) => {
  if (!value) return ''
  const d = parseServerTime(value)
  if (!d || Number.isNaN(d.getTime())) return ''
  return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(
    d.getHours()
  ).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

onMounted(load)
</script>

<style scoped>
.workbench {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* a-spin 会在内容外再包一层 .ant-spin-container，flex gap 传不进去，这里补上 */
.workbench :deep(.ant-spin-container) {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* ---------------- 顶部概览 ---------------- */
.hero {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  padding: 28px 30px;
  border-radius: var(--brand-radius-card);
  background:
    radial-gradient(120% 160% at 88% -10%, rgba(201, 255, 61, 0.22) 0%, transparent 55%),
    linear-gradient(120deg, #0b3fd6 0%, #146bff 52%, #2f8bff 100%);
  color: #fff;
  overflow: hidden;
}
.hero::after {
  content: '';
  position: absolute;
  inset: 0;
  background-image: linear-gradient(rgba(255, 255, 255, 0.06) 1px, transparent 1px),
    linear-gradient(90deg, rgba(255, 255, 255, 0.06) 1px, transparent 1px);
  background-size: 46px 46px;
  mask-image: radial-gradient(75% 90% at 20% 0%, #000 0%, transparent 75%);
  pointer-events: none;
}
.hero-main {
  position: relative;
  z-index: 1;
  min-width: 0;
  flex: 1 1 auto;
}
.hero-eyebrow {
  font-size: 12px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  opacity: 0.78;
}
.hero-title {
  margin: 8px 0 6px;
  font-size: 28px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: #fff;
}
.hero-desc {
  margin: 0;
  font-size: 13.5px;
  opacity: 0.9;
  max-width: 620px;
}
.hero-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 16px;
  max-width: 100%;
}
.chip {
  display: inline-flex;
  align-items: center;
  padding: 5px 12px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.16);
  border: 1px solid rgba(255, 255, 255, 0.22);
  font-size: 12px;
  font-weight: 600;
  backdrop-filter: blur(4px);
}
.chip::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--brand-lime);
  margin-right: 7px;
}
.chip.warn::before {
  background: #ffd166;
}
.hero-badge {
  position: relative;
  z-index: 1;
  display: grid;
  place-items: center;
  width: 92px;
  height: 92px;
  border-radius: 26px;
  background: rgba(255, 255, 255, 0.14);
  border: 1px solid rgba(255, 255, 255, 0.26);
  font-size: 42px;
  color: #fff;
  flex: 0 0 auto;
}

/* ---------------- 四张主卡 ---------------- */
.kpi-row {
  margin-top: 0;
}
.kpi {
  height: 100%;
  padding: 18px 20px 16px;
  background: var(--brand-surface);
  border: 1px solid var(--brand-border);
  border-radius: 16px;
  cursor: pointer;
  transition: transform 0.18s ease, box-shadow 0.18s ease, border-color 0.18s ease;
}
.kpi:hover {
  transform: translateY(-2px);
  border-color: #d3ddec;
  box-shadow: 0 10px 26px rgba(17, 24, 39, 0.07);
}
.kpi-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.kpi-label {
  font-size: 13px;
  color: var(--brand-text-secondary);
}
.kpi-icon {
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  border-radius: 10px;
  font-size: 17px;
  background: var(--brand-blue-soft);
  color: var(--brand-blue);
}
.kpi-value {
  margin: 8px 0 2px;
  font-size: 32px;
  font-weight: 800;
  letter-spacing: -0.03em;
  color: var(--brand-text);
  font-variant-numeric: tabular-nums;
}
.kpi-foot {
  font-size: 12px;
  color: var(--brand-text-tertiary);
}
.kpi-foot .arrow {
  opacity: 0;
  transition: opacity 0.18s ease, transform 0.18s ease;
  display: inline-block;
}
.kpi:hover .kpi-foot .arrow {
  opacity: 1;
  transform: translateX(2px);
}
.tone-green .kpi-icon {
  background: #e6f9f0;
  color: #12b981;
}
.tone-cyan .kpi-icon {
  background: #e6f6ff;
  color: #0ea5e9;
}
.tone-amber .kpi-icon {
  background: #fff5e6;
  color: #f59e0b;
}

/* ---------------- 细指标 ---------------- */
.tiles {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
.tile {
  padding: 14px 16px;
  background: var(--brand-surface);
  border: 1px solid var(--brand-border);
  border-radius: 14px;
}
.tile-label {
  font-size: 12px;
  color: var(--brand-text-tertiary);
}
.tile-value {
  margin: 6px 0 2px;
  font-size: 22px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: var(--brand-text);
  font-variant-numeric: tabular-nums;
}
.tile-value.ok {
  color: #12b981;
}
.tile-value.warn {
  color: #f59e0b;
}
.tile-value.bad {
  color: #e11d48;
}
.tile-extra {
  font-size: 11.5px;
  color: var(--brand-text-tertiary);
}

/* ---------------- 面板 ---------------- */
.mid-row {
  align-items: stretch;
}
.panel {
  height: 100%;
  padding: 18px 20px;
  background: var(--brand-surface);
  border: 1px solid var(--brand-border);
  border-radius: 16px;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}
.panel-title {
  font-size: 14.5px;
  font-weight: 700;
  color: var(--brand-text);
}
.panel-link {
  font-size: 12.5px;
  color: var(--brand-blue);
}
.legend {
  font-size: 12px;
  color: var(--brand-text-tertiary);
}
.legend .dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  margin: 0 5px 0 10px;
}
.legend .dot.recv {
  background: #146bff;
}
.legend .dot.send {
  background: #12b981;
}
.chart-wrap {
  position: relative;
  min-height: 268px;
}
.chart {
  height: 268px;
}
.chart-empty {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  color: var(--brand-text-tertiary);
  font-size: 13px;
}
.chart-empty :deep(.anticon) {
  font-size: 30px;
  color: #c8d2e0;
}
.chart-empty p {
  margin: 6px 0 0;
  font-weight: 600;
  color: var(--brand-text-secondary);
}
.chart-empty span {
  font-size: 12px;
}

.bot-panel {
  display: flex;
  flex-direction: column;
}
.empty {
  padding: 26px 0;
  text-align: center;
  color: var(--brand-text-tertiary);
  font-size: 13px;
}
.bot-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 8px;
  border-radius: 12px;
  cursor: pointer;
  transition: background 0.16s ease;
}
.bot-row:hover {
  background: var(--brand-surface-muted);
}
.bot-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #cbd5e1;
  flex: 0 0 auto;
}
.bot-dot.on {
  background: #12b981;
  box-shadow: 0 0 0 4px rgba(18, 185, 129, 0.16);
}
.bot-info {
  min-width: 0;
  flex: 1 1 auto;
}
.bot-name {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--brand-text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.bot-tag {
  margin-left: 6px;
  font-size: 10px;
  line-height: 16px;
  padding: 0 6px;
}
.bot-meta {
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--brand-text-tertiary);
}
.bot-side {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
}
.state {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 8px;
  border-radius: 99px;
  letter-spacing: 0.02em;
}
.state.on {
  color: #0b8f63;
  background: #e6f9f0;
}
.state.off {
  color: #8a93a3;
  background: #f2f5f9;
}
.quota-text {
  margin-top: 4px;
  font-size: 10.5px;
  color: var(--brand-text-tertiary);
  font-variant-numeric: tabular-nums;
}

/* ---------------- 快捷操作 ---------------- */
.quick-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 10px;
}
.quick-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 16px 8px;
  border-radius: 14px;
  border: 1px solid var(--brand-border);
  background: var(--brand-surface);
  color: var(--brand-text-secondary);
  font-size: 12.5px;
  cursor: pointer;
  transition: all 0.16s ease;
}
.quick-item:hover {
  border-color: var(--brand-blue);
  color: var(--brand-blue);
  background: var(--brand-blue-soft);
}
.quick-icon {
  font-size: 18px;
}

@media (max-width: 1200px) {
  .tiles {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .quick-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}
@media (max-width: 768px) {
  .hero {
    padding: 22px;
  }
  .hero-badge {
    display: none;
  }
  .tiles {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .quick-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>

@media (max-width: 768px) {
  .hero {
    padding: 20px 18px;
    border-radius: 16px;
  }
  .hero-title {
    font-size: 22px;
  }
  .hero-desc {
    font-size: 12.5px;
  }
  .hero-chips {
    margin-top: 12px;
  }
  .chip {
    font-size: 11.5px;
    padding: 4px 10px;
  }
  .kpi {
    padding: 14px 16px 12px;
  }
  .kpi-value {
    font-size: 26px;
  }
  .tile {
    padding: 12px;
  }
  .tile-value {
    font-size: 18px;
  }
  .chart,
  .chart-wrap {
    min-height: 210px;
  }
  .chart {
    height: 210px;
  }
  .panel {
    padding: 14px;
  }
  .quick-item {
    padding: 12px 8px;
    font-size: 12px;
  }
  .tiles {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .quick-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}