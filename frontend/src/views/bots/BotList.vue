<template>
  <div class="bot-list">
    <!-- 待后端提供：列表关键字搜索 / 按通道筛选（需要 GET /v1/bots 支持 q、transport 查询参数） -->
    <PageHeader title="我的机器人" :subtitle="`共 ${total} 个机器人 · 通道与在线状态一览`">
      <template #extra>
        <a-button :loading="loading" @click="loadBots">刷新</a-button>
        <a-button @click="goQuick">快捷添加</a-button>
        <a-button type="primary" @click="goAdd">绑定机器人</a-button>
      </template>
    </PageHeader>

    <!-- 空态给一块品牌首屏：新用户第一眼就知道这平台干什么、下一步点哪 -->
    <section v-if="!loading && total === 0" class="brand-hero">
      <div class="hero-grid brand-grid" />
      <div class="hero-glow" />
      <div class="hero-copy">
        <span class="hero-pill"><span class="pill-dot" />官方托管 · 双通道接入</span>
        <h1 class="hero-title">
          把机器人<br />
          托付给 <span class="hero-accent">QBot</span>
        </h1>
        <p class="hero-sub">
          填 AppID / AppSecret 就能上线：凭据加密代持、Webhook 与 WebSocket 任选，
          插件、快捷回复、自定义 API 一套配齐。
        </p>
        <div class="hero-actions">
          <a-button type="primary" size="large" @click="goAdd">绑定第一个机器人</a-button>
          <a-button size="large" @click="openBatch">批量导入</a-button>
        </div>
      </div>
      <BrandMark class="hero-mark" :size="132" />
    </section>

    <a-card v-if="loading || total > 0" :bordered="false" :class="{ 'list-card--mobile': isMobile }">
      <!-- 手机：表格塞不下 6 列，改成卡片列表，一屏一台机器人看得清 -->
      <template v-if="isMobile">
        <a-skeleton v-if="loading && !bots.length" active :paragraph="{ rows: 4 }" />
        <a-empty v-else-if="!bots.length" description="还没有绑定机器人">
          <a-button type="primary" @click="goAdd">现在绑定第一个机器人</a-button>
        </a-empty>
        <div v-else class="bot-cards">
          <article
            v-for="record in bots"
            :key="record.id"
            class="bot-card"
            @click="goDetail(record)"
          >
            <div class="bot-card-head">
              <a-avatar v-if="record.avatar" :src="record.avatar" :size="38" />
              <a-avatar v-else :size="38" class="avatar-fallback">
                {{ initialOf(record) }}
              </a-avatar>
              <div class="bot-card-title">
                <div class="bot-name">{{ record.remark || record.name || '未命名机器人' }}</div>
                <div class="bot-appid mono">{{ record.appid || '-' }}</div>
              </div>
              <span class="state">
                <span class="dot" :style="{ background: onlineInfo(record).color }" />
                <span :style="{ color: onlineInfo(record).color }">
                  {{ onlineInfo(record).text }}
                </span>
              </span>
            </div>

            <div class="bot-card-tags">
              <a-tag :color="record.transport === 'websocket' ? 'green' : 'blue'">
                {{ record.transport === 'websocket' ? 'WebSocket' : 'Webhook' }}
              </a-tag>
              <a-tag v-if="record.remark && record.name && record.remark !== record.name" color="blue">
                {{ record.name }}
              </a-tag>
            </div>

            <div class="bot-card-stats">
              <div class="stat">
                <span class="stat-label">今日收发</span>
                <span class="stat-value">
                  收 {{ num(record.today_received) }} / 发 {{ num(record.today_sent) }}
                </span>
              </div>
              <div class="stat">
                <span class="stat-label">配额</span>
                <span class="stat-value">{{ num(record.quota_used) }} / {{ num(record.quota) }}</span>
              </div>
            </div>

            <div class="bot-card-foot" @click.stop>
              <span class="muted">最近事件 {{ fmtTime(record.last_event_at) }}</span>
              <a-space size="small">
                <a-button size="small" @click="goDetail(record)">详情</a-button>
                <a-button size="small" @click="goAI(record)">AI</a-button>
                <a-button
                  size="small"
                  :loading="verifyingId === record.id"
                  @click="handleVerify(record)"
                >
                  校验
                </a-button>
                <a-popconfirm
                  title="删除后密钥、订阅与消息记录都会清除，确认删除？"
                  ok-text="删除"
                  cancel-text="取消"
                  ok-type="danger"
                  @confirm="handleRemove(record)"
                >
                  <a-button size="small" danger>删除</a-button>
                </a-popconfirm>
              </a-space>
            </div>
          </article>
        </div>
      </template>

      <a-table
        v-else
        :columns="columns"
        :data-source="bots"
        :loading="loading"
        row-key="id"
        :pagination="false"
        :scroll="{ x: 1040 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'bot'">
            <div class="bot-cell">
              <a-avatar v-if="record.avatar" :src="record.avatar" :size="40" />
              <a-avatar v-else :size="40" class="avatar-fallback">
                {{ initialOf(record) }}
              </a-avatar>
              <div class="bot-meta">
                <div class="bot-name">
                  <!-- 备注优先：备注默认就是真实昵称，用户改过才显示两个 -->
                  <span>{{ record.remark || record.name || '未命名机器人' }}</span>
                  <a-tag
                    v-if="record.remark && record.name && record.remark !== record.name"
                    color="blue"
                  >{{ record.name }}</a-tag>
                </div>
                <div class="bot-appid">{{ record.appid || '-' }}</div>
              </div>
            </div>
          </template>

          <template v-else-if="column.key === 'transport'">
            <a-tag :color="record.transport === 'websocket' ? 'green' : 'blue'">
              {{ record.transport === 'websocket' ? 'WebSocket' : 'Webhook' }}
            </a-tag>
          </template>

          <template v-else-if="column.key === 'online'">
            <a-tooltip :title="onlineInfo(record).hint">
              <span class="state">
                <span class="dot" :style="{ background: onlineInfo(record).color }" />
                <span :style="{ color: onlineInfo(record).color }">{{ onlineInfo(record).text }}</span>
              </span>
            </a-tooltip>
          </template>

          <template v-else-if="column.key === 'traffic'">
            <!-- 今日用 message_quota_usage 的按天数据；累计值放 tooltip，别混在一起 -->
            <a-tooltip>
              <template #title>
                今日（UTC）：收 {{ num(record.today_received) }} · 发 {{ num(record.today_sent) }}
                <br />
                累计：收 {{ num(record.message_received) }} · 发 {{ num(record.message_sent) }}
              </template>
              <div class="traffic">
                <span>收 {{ num(record.today_received) }}</span>
                <span class="sep">/</span>
                <span>发 {{ num(record.today_sent) }}</span>
              </div>
            </a-tooltip>
            <div class="traffic-sub">配额 {{ num(record.quota_used) }} / {{ num(record.quota) }}</div>
          </template>

          <template v-else-if="column.key === 'last_event_at'">
            <span class="muted">{{ fmtTime(record.last_event_at) }}</span>
          </template>

          <template v-else-if="column.key === 'action'">
            <a-space size="small">
              <a-button type="link" size="small" @click="goDetail(record)">详情</a-button>
              <a-button type="link" size="small" @click="goAI(record)">AI 对话</a-button>
              <a-button
                type="link"
                size="small"
                :loading="verifyingId === record.id"
                @click="handleVerify(record)"
              >
                重新校验
              </a-button>
              <a-popconfirm
                title="删除后该机器人的密钥、订阅与消息记录都会清除，确认删除？"
                ok-text="删除"
                cancel-text="取消"
                ok-type="danger"
                @confirm="handleRemove(record)"
              >
                <a-button type="link" size="small" danger>删除</a-button>
              </a-popconfirm>
            </a-space>
          </template>
        </template>

        <template #emptyText>
          <a-empty description="还没有绑定机器人">
            <a-button type="primary" @click="goAdd">现在绑定第一个机器人</a-button>
          </a-empty>
        </template>
      </a-table>
    </a-card>

    <!-- ============================ 批量导入 ============================ -->
    <a-drawer
      v-model:open="batchOpen"
      title="批量导入机器人"
      :width="720"
      placement="right"
      :body-style="{ padding: '20px 24px' }"
      @close="resetBatch"
    >
      <a-steps
        :current="batchResult ? 2 : parsedRows.length ? 1 : 0"
        size="small"
        class="batch-steps"
      >
        <a-step title="粘贴 CSV" />
        <a-step title="确认预览" />
        <a-step title="导入结果" />
      </a-steps>

      <a-alert type="info" show-icon class="block-alert" message="一行一个机器人，格式 appid,secret,备注">
        <template #description>
          备注可留空；空行与 <span class="mono">#</span> 开头的行会被忽略。
          AppID 已被绑定的会跳过并给出原因，单条失败不影响其他条。
        </template>
      </a-alert>

      <a-textarea
        v-model:value="batchText"
        :rows="7"
        :disabled="!!batchResult"
        class="batch-input"
        placeholder="1030123456,Kd8fJ2msLq0aPz9x,客服机器人&#10;1030654321,Zx7cV1nbMp3qRs5t,测试号&#10;# 这一行是注释，会被忽略"
      />

      <div class="batch-toolbar">
        <div class="batch-transport">
          <span class="hint">接入通道</span>
          <a-radio-group
            v-model:value="batchTransport"
            size="small"
            button-style="solid"
            :disabled="!!batchResult"
          >
            <a-radio-button value="webhook">Webhook</a-radio-button>
            <a-radio-button value="websocket">WebSocket</a-radio-button>
          </a-radio-group>
          <span v-if="batchTransport === 'webhook'" class="hint">
            导入后每条机器人会各自生成回调地址（在机器人详情里复制），再到开放平台逐条填。
          </span>
          <span v-else class="hint">
            导入后平台立刻为每条建立网关连接（同一 AppID 只允许一条连接）。
          </span>
        </div>
        <a-space wrap>
          <a-checkbox v-model:checked="batchSkipVerify">跳过凭据校验（离线导入）</a-checkbox>
          <span class="hint">不跳过时每条都会先调 /users/@me 校验密钥，假密钥会被单独标记失败。</span>
        </a-space>
      </div>

      <template v-if="parsedRows.length && !batchResult">
        <a-divider orientation="left">
          预览（{{ validRows.length }} 条可导入<template v-if="invalidRows.length">，{{ invalidRows.length }} 条格式有问题</template>）
        </a-divider>
        <a-table
          :columns="batchColumns"
          :data-source="parsedRows"
          row-key="key"
          size="small"
          :pagination="false"
          :scroll="{ y: 260 }"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'appid'">
              <span class="mono">{{ record.appid || '—' }}</span>
            </template>
            <template v-else-if="column.key === 'secret_tail'">
              <span class="mono">{{ record.tail ? `****${record.tail}` : '—' }}</span>
            </template>
            <template v-else-if="column.key === 'remark'">
              <span :class="record.remark ? '' : 'hint'">{{ record.remark || '（无）' }}</span>
            </template>
            <template v-else-if="column.key === 'state'">
              <a-tag v-if="record.error" color="red">{{ record.error }}</a-tag>
              <a-tag v-else color="green">待导入</a-tag>
            </template>
          </template>
        </a-table>
      </template>

      <template v-if="batchResult">
        <a-divider orientation="left">导入结果</a-divider>
        <a-space wrap class="batch-summary">
          <a-tag color="green">成功 {{ batchResult.succeeded.length }} 条</a-tag>
          <a-tag :color="batchResult.failed.length ? 'red' : 'default'">
            失败 {{ batchResult.failed.length }} 条
          </a-tag>
        </a-space>

        <div v-if="batchResult.succeeded.length" class="result-block">
          <div class="result-title">已导入</div>
          <a-tag
            v-for="item in batchResult.succeeded"
            :key="`ok-${item.appid}`"
            color="green"
            class="result-tag"
          >
            {{ item.appid }}
          </a-tag>
        </div>

        <div v-if="batchResult.failed.length" class="result-block">
          <div class="result-title">未导入</div>
          <div v-for="item in batchResult.failed" :key="`fail-${item.appid}-${item.reason}`" class="fail-row">
            <span class="mono fail-appid">{{ item.appid || '—' }}</span>
            <span class="error-text">{{ item.reason }}</span>
          </div>
        </div>
      </template>

      <template #footer>
        <div class="drawer-footer">
          <a-button @click="closeBatch">{{ batchResult ? '关闭' : '取消' }}</a-button>
          <a-button
            v-if="!batchResult"
            type="primary"
            :loading="batchSubmitting"
            :disabled="!parsedRows.length || batchSubmitting"
            @click="submitBatch"
          >
            确认导入（{{ validRows.length }} 条）
          </a-button>
          <a-button v-else-if="batchResult.succeeded.length" type="primary" @click="closeBatch">
            查看列表
          </a-button>
        </div>
      </template>
    </a-drawer>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import dayjs from 'dayjs'
import PageHeader from '@/components/PageHeader.vue'
import BrandMark from '@/components/BrandMark.vue'
import { botsApi } from '@/api/bots'
import { useBreakpoint } from '@/composables/useBreakpoint'

const router = useRouter()

const { isMobile } = useBreakpoint()

const loading = ref(false)
const bots = ref([])
const total = ref(0)
const verifyingId = ref(null)

const columns = [
  { title: '机器人', key: 'bot', width: 260 },
  { title: '通道', key: 'transport', width: 120 },
  { title: '在线状态', key: 'online', width: 150 },
  { title: '今日收发', key: 'traffic', width: 170 },
  { title: '最近事件', key: 'last_event_at', width: 180 },
  { title: '操作', key: 'action', width: 260, fixed: 'right' },
]

// 字段可能是 null / undefined / 字符串，统一成数字，避免 NaN 显示
const num = (value) => {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : 0
}

// 后端时间是 datetime.utcnow（无时区），补 Z 后转本地时间展示
const fmtTime = (value) => {
  if (!value) return '暂无'
  const raw = String(value)
  const iso = /[zZ]|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : `${raw.replace(' ', 'T')}Z`
  const parsed = dayjs(iso)
  return parsed.isValid() ? parsed.format('YYYY-MM-DD HH:mm') : raw
}

const initialOf = (record) => {
  const base = record.name || record.remark || record.appid || '?'
  return String(base).slice(0, 1).toUpperCase()
}

// 通道不同，在线的判定依据也不同：
// webhook 看 QQ 是否真的回调校验过；websocket 看平台侧网关状态
const WS_STATE = {
  online: { color: '#52c41a', text: '在线' },
  connecting: { color: '#faad14', text: '连接中' },
  reconnecting: { color: '#faad14', text: '重连中' },
  error: { color: '#ff4d4f', text: '连接异常' },
  offline: { color: '#bfbfbf', text: '未连接' },
}

const onlineInfo = (record) => {
  if (record.transport === 'websocket') {
    const status = record.ws_status || 'offline'
    const state = WS_STATE[status] || { color: '#bfbfbf', text: status }
    return { ...state, hint: record.ws_last_error || `WebSocket 状态：${status}` }
  }
  if (record.callback_verified) {
    return { color: '#52c41a', text: '回调已验证', hint: record.callback_url || 'QQ 回调已打通' }
  }
  return {
    color: '#faad14',
    text: '待验证',
    hint: `还没收到 QQ 的回调校验，请确认开放平台填的是 ${record.callback_url || '回调地址'}`,
  }
}

const loadBots = async () => {
  loading.value = true
  try {
    const res = await botsApi.list()
    const data = res.data || {}
    bots.value = Array.isArray(data.bots) ? data.bots : []
    total.value = num(data.total ?? bots.value.length)
  } catch (error) {
    // 4xx/5xx 的提示由 axios 拦截器统一给出，这里只兜底网络异常
    if (!error?.response) message.error('机器人列表加载失败，请检查网络')
  } finally {
    loading.value = false
  }
}

const handleVerify = async (record) => {
  verifyingId.value = record.id
  try {
    const res = await botsApi.verify(record.id)
    const data = res.data || {}
    message.success(data.message || '凭据校验通过')
    await loadBots()
  } catch (error) {
    if (!error?.response) message.error('校验失败，请检查网络')
  } finally {
    verifyingId.value = null
  }
}

const handleRemove = async (record) => {
  try {
    await botsApi.remove(record.id)
    message.success('机器人已删除')
    await loadBots()
  } catch (error) {
    if (!error?.response) message.error('删除失败，请检查网络')
  }
}

const goAdd = () => router.push('/bots/add')
const goQuick = () => router.push('/bots/quick')
const goDetail = (record) => router.push(`/bots/${record.id}`)
const goAI = (record) => router.push(`/bots/${record.id}/ai`)

/* ------------------------------ 批量导入 ------------------------------ */
// 粘贴 CSV → 本地预览 → 确认后逐条提交，后端返回成功/失败明细
const batchOpen = ref(false)
const batchText = ref('')
const batchSkipVerify = ref(false)
const batchSubmitting = ref(false)
const batchResult = ref(null)
// 整批用哪个通道：Webhook 要给每条填回调地址，WebSocket 平台主动连网关
const batchTransport = ref('webhook')

const batchColumns = [
  { title: 'AppID', key: 'appid', width: 200 },
  { title: '密钥末四位', key: 'secret_tail', width: 130 },
  { title: '备注', key: 'remark', width: 160 },
  { title: '状态', key: 'state', width: 150 },
]

// 忽略空行与 # 开头的注释行
const rawLines = computed(() =>
  String(batchText.value || '')
    .split(/\r?\n/)
    .map((line, index) => ({ text: line.trim(), line: index + 1 }))
    .filter((item) => item.text && !item.text.startsWith('#')),
)

const parsedRows = computed(() =>
  rawLines.value.map(({ text, line }) => {
    const parts = text.split(',').map((part) => part.trim())
    const appid = parts[0] || ''
    const secret = parts[1] || ''
    // 备注里允许出现逗号，把后面所有字段拼回来
    const remark = parts.slice(2).join(',').trim()
    let error = ''
    if (!appid) error = '缺少 AppID'
    else if (!secret) error = '缺少 AppSecret'
    else if (secret.length < 8) error = 'AppSecret 少于 8 位'
    return {
      key: `${line}-${appid}`,
      line,
      appid,
      secret,
      remark,
      tail: secret ? secret.slice(-4) : '',
      error,
    }
  }),
)

const validRows = computed(() => parsedRows.value.filter((row) => !row.error))
const invalidRows = computed(() => parsedRows.value.filter((row) => row.error))

const openBatch = () => {
  batchOpen.value = true
}

const resetBatch = () => {
  batchText.value = ''
  batchResult.value = null
  batchSkipVerify.value = false
  batchTransport.value = 'webhook'
}

const closeBatch = () => {
  batchOpen.value = false
  resetBatch()
  loadBots()
}

const submitBatch = async () => {
  const rows = validRows.value
  const localFailed = invalidRows.value.map((row) => ({
    appid: row.appid || `第 ${row.line} 行`,
    reason: row.error,
  }))

  if (!rows.length && !localFailed.length) {
    message.warning('没有可导入的内容')
    return
  }

  batchSubmitting.value = true
  try {
    let succeeded = []
    let failed = [...localFailed]

    if (rows.length) {
      const res = await botsApi.batchImport({
        items: rows.map((row) => ({
          appid: row.appid,
          secret: row.secret,
          remark: row.remark || null,
          transport: batchTransport.value,
        })),
        skip_verify: batchSkipVerify.value,
        transport: batchTransport.value,
      })
      const data = res.data || {}
      succeeded = Array.isArray(data.succeeded) ? data.succeeded : []
      failed = failed.concat(Array.isArray(data.failed) ? data.failed : [])
    }

    batchResult.value = { succeeded, failed }
    if (succeeded.length) {
      message.success(`导入完成：成功 ${succeeded.length} 条，失败 ${failed.length} 条`)
    } else {
      message.warning(`没有导入成功的条目，失败 ${failed.length} 条`)
    }
  } catch (error) {
    // 4xx 的 detail 由 axios 拦截器统一提示
    if (!error?.response) message.error('批量导入失败，请检查网络')
  } finally {
    batchSubmitting.value = false
  }
}

onMounted(loadBots)
</script>

<style scoped>
/* ---------------- 空态品牌首屏 ---------------- */
.brand-hero {
  position: relative;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 32px;
  padding: 44px 48px;
  margin-bottom: 20px;
  border-radius: 28px;
  background: var(--brand-ink);
  color: #fff;
}

.hero-grid {
  position: absolute;
  inset: 0;
  opacity: 0.5;
  background-image:
    linear-gradient(rgba(255, 255, 255, 0.07) 1px, transparent 1px),
    linear-gradient(90deg, rgba(255, 255, 255, 0.07) 1px, transparent 1px);
  background-size: 56px 56px;
  mask-image: linear-gradient(to right, black, transparent 70%);
  -webkit-mask-image: linear-gradient(to right, black, transparent 70%);
  pointer-events: none;
}

.hero-glow {
  position: absolute;
  right: -80px;
  top: -120px;
  width: 380px;
  height: 380px;
  border-radius: 50%;
  background: rgba(201, 255, 61, 0.22);
  filter: blur(80px);
  pointer-events: none;
}

.hero-copy {
  position: relative;
  max-width: 560px;
}

.hero-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  border-radius: 999px;
  border: 1px solid rgba(201, 255, 61, 0.35);
  color: var(--brand-lime);
  font-size: 11.5px;
  font-weight: 700;
  letter-spacing: 0.04em;
}

.pill-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--brand-lime);
}

.hero-title {
  margin: 18px 0 0;
  font-size: clamp(2rem, 3.4vw, 2.9rem);
  font-weight: 900;
  line-height: 0.98;
  letter-spacing: -0.055em;
  color: #fff;
}

.hero-accent {
  color: var(--brand-lime);
}

.hero-sub {
  margin-top: 16px;
  font-size: 13.5px;
  line-height: 1.75;
  color: rgba(255, 255, 255, 0.66);
  max-width: 460px;
}

.hero-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 24px;
}

.hero-mark {
  position: relative;
  flex: none;
  filter: drop-shadow(0 24px 40px rgba(0, 0, 0, 0.28));
}

@media (max-width: 860px) {
  .brand-hero {
    padding: 32px 26px;
  }

  .hero-mark {
    display: none;
  }
}

.bot-cell {
  display: flex;
  align-items: center;
  gap: 12px;
}

/* ---------------- 手机卡片列表 ---------------- */
/* 卡片自己已经是「卡片」，外层这张就别再套一层边框和内边距 */
.list-card--mobile {
  background: transparent !important;
  box-shadow: none !important;
}
.list-card--mobile :deep(.ant-card-body) {
  padding: 0 !important;
}

.bot-cards {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.bot-card {
  padding: 14px;
  border: 1px solid var(--brand-border);
  border-radius: 14px;
  background: var(--brand-surface);
  cursor: pointer;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

.bot-card:active {
  border-color: var(--brand-blue);
  box-shadow: 0 0 0 3px rgba(20, 107, 255, 0.12);
}

.bot-card-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.bot-card-title {
  min-width: 0;
  flex: 1 1 auto;
}

.bot-card-title .bot-name {
  font-size: 14.5px;
  font-weight: 700;
  color: var(--brand-text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.bot-card-title .bot-appid {
  font-size: 11.5px;
  color: var(--brand-text-tertiary);
  margin-top: 2px;
}

.bot-card-tags {
  margin-top: 10px;
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.bot-card-stats {
  margin-top: 10px;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.bot-card-stats .stat {
  background: var(--brand-surface-muted);
  border-radius: 10px;
  padding: 8px 10px;
}

.bot-card-stats .stat-label {
  display: block;
  font-size: 11px;
  color: var(--brand-text-tertiary);
}

.bot-card-stats .stat-value {
  display: block;
  margin-top: 2px;
  font-size: 13px;
  font-weight: 700;
  color: var(--brand-text);
  font-variant-numeric: tabular-nums;
}

.bot-card-foot {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--brand-border-soft);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.avatar-fallback {
  background: var(--apple-blue);
  color: #fff;
  font-weight: 600;
}

.bot-meta {
  min-width: 0;
}

.bot-name {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 500;
  color: var(--apple-text);
}

.bot-appid {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  color: var(--apple-text-tertiary);
  word-break: break-all;
}

.state {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
}

.traffic {
  font-size: 13px;
  color: var(--apple-text);
}

.traffic .sep {
  margin: 0 4px;
  color: var(--apple-border);
}

.traffic-sub {
  font-size: 12px;
  color: var(--apple-text-tertiary);
}

.muted {
  color: var(--apple-text-secondary);
}

/* 批量导入抽屉 */
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}

.hint {
  color: var(--apple-text-tertiary);
  font-size: 12px;
  line-height: 1.6;
}

.block-alert {
  margin-bottom: 16px;
}

.batch-steps {
  margin-bottom: 16px;
}

.batch-input {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
  line-height: 1.7;
}

.batch-toolbar {
  margin: 12px 0;
}

.batch-transport {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.batch-summary {
  margin-bottom: 12px;
}

.result-block {
  margin-bottom: 14px;
}

.result-title {
  font-size: 12px;
  color: var(--apple-text-tertiary);
  margin-bottom: 6px;
}

.result-tag {
  margin: 0 6px 6px 0;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.fail-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 6px 0;
  border-bottom: 1px dashed var(--apple-bg);
}

.fail-row:last-child {
  border-bottom: none;
}

.fail-appid {
  min-width: 160px;
  color: var(--apple-text-secondary);
}

.error-text {
  color: #cf1322;
  font-size: 13px;
  word-break: break-word;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
