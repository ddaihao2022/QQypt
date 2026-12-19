<template>
  <div class="ai-index">
    <PageHeader
      title="AI 对话"
      subtitle="用 TokenDance 替代平台 AI 额度：连接你自己的 TokenDance 账号，机器人按 TokenDance 账户用量计费"
    />

    <a-spin :spinning="loading">
      <!-- TokenDance 连接状态与恢复引导 -->
      <a-card :bordered="false" class="section td-card">
        <template #title>
          <div class="td-title">
            <span class="td-brand">TokenDance</span>
            <a-tag v-if="td.connected && td.status === 'connected'" color="green">已连接</a-tag>
            <a-tag v-else-if="td.connected" color="orange">{{ actionLabel(td.recovery_action) }}</a-tag>
            <a-tag v-else color="default">未连接</a-tag>
          </div>
        </template>
        <template #extra>
          <a-button :loading="statusLoading" size="small" @click="load">刷新状态</a-button>
        </template>

        <a-alert
          v-if="!td.connected"
          type="warning"
          show-icon
          class="mb"
          message="还没有连接 TokenDance 账号"
          description="QBot 的旧 AI 额度包已停止售卖与扣费。连接 TokenDance 后，在机器人「AI 对话」配置里选模型即可使用；费用从你的 TokenDance 账户按量扣除，不经过 QBot 钱包。"
        />

        <template v-else>
          <div class="td-figures">
            <div class="td-fig">
              <div class="fig-label">已授权 API Key</div>
              <div class="key-hint">{{ td.key_hint || '已加密保存' }}</div>
            </div>
            <div class="td-fig">
              <div class="fig-label">最近授权</div>
              <div class="fig-value-sm">{{ fmtTime(td.authorized_at) }}</div>
            </div>
            <div class="td-fig">
              <div class="fig-label">最近使用</div>
              <div class="fig-value-sm">{{ td.last_used_at ? fmtTime(td.last_used_at) : '尚未使用' }}</div>
            </div>
          </div>

          <a-alert
            v-if="td.recovery_action"
            :type="td.recovery_action === 'top_up_balance' ? 'warning' : 'error'"
            show-icon
            class="mb"
            :message="actionLabel(td.recovery_action)"
            :description="td.recovery_message"
          >
            <template #action>
              <a-button
                v-if="td.recovery_action === 'top_up_balance'"
                size="small"
                type="primary"
                @click="topupOpen = true"
              >
                去充值并恢复
              </a-button>
              <a-button
                v-if="td.recovery_action !== 'top_up_balance'"
                size="small"
                type="primary"
                :loading="connecting"
                @click="connect"
              >
                重新连接
              </a-button>
            </template>
          </a-alert>
        </template>

        <div class="td-actions">
          <a-button
            v-if="!td.connected"
            type="primary"
            :loading="connecting"
            :disabled="statusLoading"
            @click="connect"
          >
            连接 TokenDance
          </a-button>
          <template v-else>
            <a-button type="primary" :loading="connecting" @click="connect">重新授权</a-button>
            <a-button @click="topupOpen = true">充值余额</a-button>
            <a-button :disabled="td.needs_reauth" @click="loadPricing">查看分润价目</a-button>
            <a-popconfirm
              title="断开后会删除 QBot 本地保存的 TokenDance Key，机器人 AI 将暂停，确定断开？"
              ok-text="断开"
              cancel-text="取消"
              @confirm="disconnect"
            >
              <a-button danger :loading="disconnecting">断开连接</a-button>
            </a-popconfirm>
          </template>
          <span class="hint">
            授权由 TokenDance 官方 OAuth + PKCE 完成；Key 仅加密保存在 QBot 服务端，前端拿不到明文。
          </span>
        </div>
        <div class="attribution">
          <span class="attr-label">应用归因 App URL</span>
          <code>{{ td.app_url || 'https://qqbot.sparkmaker.online/' }}</code>
          <span class="hint">模型请求会带 X-App-URL 请求头，与 OAuth 授权使用同一个地址。</span>
        </div>
      </a-card>

      <a-card :bordered="false" class="section">
        <template #title>机器人</template>
        <template #extra>
          <span class="hint">共 {{ bots.length }} 台</span>
        </template>

        <a-alert
          v-if="bots.length && !td.connected"
          type="info"
          show-icon
          class="mb"
          message="连接 TokenDance 后机器人 AI 才能回复"
          description="现有机器人的 AI 模型已切换为 TokenDance 模型（默认 deepseek-v4.1-flash）。连接账号后无需重新购买 QBot 额度；如仍在使用旧平台模型，请进入机器人 AI 配置确认模型。"
        />

        <a-table
          v-if="bots.length"
          :columns="columns"
          :data-source="bots"
          :pagination="false"
          row-key="bot_id"
          size="middle"
          :custom-row="(record) => ({ onClick: () => goConfig(record), style: 'cursor: pointer' })"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'name'">
              <div class="bot-name">{{ record.name }}</div>
              <div class="bot-appid">{{ record.appid }}</div>
            </template>
            <template v-else-if="column.key === 'enabled'">
              <a-tag :color="record.enabled ? 'green' : 'default'">
                {{ record.enabled ? '已开启' : '未开启' }}
              </a-tag>
              <a-tag v-if="record.online" color="blue" :bordered="false">在线</a-tag>
            </template>
            <template v-else-if="column.key === 'source'">
              <a-tag v-if="record.ai_source === 'platform'" color="orange" :bordered="false">旧平台路径</a-tag>
              <a-tag v-else color="blue" :bordered="false">TokenDance</a-tag>
            </template>
            <template v-else-if="column.key === 'model'">
              <span v-if="record.model_code">{{ record.ai_source === 'platform' ? modelName(record.model_code) : record.model_code }}</span>
              <span v-else class="muted">TokenDance 默认模型</span>
            </template>
            <template v-else-if="column.key === 'action'">
              <a-button type="link" size="small" @click.stop="goConfig(record)">
                {{ record.enabled ? '配置' : '去开启' }}
              </a-button>
            </template>
          </template>
        </a-table>

        <a-empty v-else-if="!loading" description="还没有绑定机器人">
          <a-button type="primary" @click="goBots">去绑定</a-button>
        </a-empty>
      </a-card>

      <div class="legacy-note">
        旧 QBot AI 额度包购买入口已下线；历史余额与调用记录保留用于对账，不再扣减。
      </div>
    </a-spin>

    <a-modal v-model:open="pricingOpen" title="TokenDance 应用分润价目" :footer="null" width="720px">
      <a-spin :spinning="pricingLoading">
        <a-alert
          v-if="pricingError"
          type="error"
          show-icon
          :message="pricingError"
          description="实时分润价目需要应用成员账号的 TokenDance API Key；当前若使用普通已连接用户 Key 可能无权限。"
        />
        <pre v-else-if="pricingText" class="pricing-pre">{{ pricingText }}</pre>
        <a-empty v-else-if="!pricingLoading" description="暂无价目数据" />
        <div class="pricing-foot">
          <span class="hint">来源：TokenDance 实时分润价目接口 · 应用 {{ td.application_id || '—' }}</span>
          <a-button size="small" :loading="pricingLoading" @click="loadPricing">刷新价目</a-button>
        </div>
      </a-spin>
    </a-modal>
    <TokenDanceTopUp v-model:open="topupOpen" @paid="onTopupPaid" />
  </div>
</template>

<script setup>
import { reactive, ref, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import PageHeader from '@/components/PageHeader.vue'
import TokenDanceTopUp from '@/components/TokenDanceTopUp.vue'
import { detailText } from '@/api'
import { aiChatApi } from '@/api/aiChat'
import { formatDateTime } from '@/utils/time'

const router = useRouter()
const route = useRoute()
const loading = ref(false)
const statusLoading = ref(false)
const connecting = ref(false)
const disconnecting = ref(false)
const bots = ref([])
const tdModels = ref([])
const pricingOpen = ref(false)
const pricingLoading = ref(false)
const pricingText = ref('')
const pricingError = ref('')
const topupOpen = ref(false)

const td = reactive({
  connected: false,
  status: 'disconnected',
  recovery_action: null,
  recovery_message: '',
  recovery_detail: '',
  needs_reauth: false,
  key_hint: '',
  app_url: 'https://qqbot.sparkmaker.online/',
  app_name: 'QBOT',
  application_id: '',
  authorized_at: null,
  last_used_at: null,
})

const columns = [
  { title: '机器人', key: 'name', width: 230 },
  { title: 'AI 状态', key: 'enabled', width: 150 },
  { title: '来源', key: 'source', width: 120 },
  { title: '模型', key: 'model', width: 190 },
  { title: '记忆轮数', key: 'context_turns', dataIndex: 'context_turns', width: 100 },
  { title: '本月调用', key: 'month_calls', dataIndex: 'month_calls', width: 100 },
  { title: '操作', key: 'action', width: 90, fixed: 'right' },
]

function fmtTime(value) {
  return formatDateTime(value, { seconds: false }) || '—'
}

function modelName(code) {
  const hit = tdModels.value.find((m) => m.id === code)
  return hit ? hit.name : code
}

function actionLabel(action) {
  if (action === 'top_up_balance') return 'TokenDance 余额不足'
  if (action === 'reauthorize_api_key') return '需要重新授权'
  if (action === 'api_key_quota') return '周期额度已用完'
  return '需要处理'
}

function oauthErrorText(code) {
  const map = {
    access_denied: '你已取消 TokenDance 授权',
    authorization_denied: 'TokenDance 授权未完成',
    invalid_state: '授权状态已失效，请重新点击连接 TokenDance',
    missing_state: '缺少授权状态，请重新发起连接',
    missing_code: 'TokenDance 未返回授权码，请重试',
    authorization_rejected: 'TokenDance 授权码无效或已过期，请重新连接',
    exchange_failed: 'TokenDance 换取授权 Key 失败，请稍后重试',
    callback_failed: 'TokenDance 授权回调处理异常，请重新连接',
  }
  return map[code] || 'TokenDance 授权失败，请重试'
}

async function loadStatus() {
  statusLoading.value = true
  try {
    const { data } = await aiChatApi.tokendanceStatus()
    Object.assign(td, {
      connected: !!data.connected,
      status: data.status || 'disconnected',
      recovery_action: data.recovery_action || null,
      recovery_message: data.recovery_message || '',
      recovery_detail: data.recovery_detail || '',
      needs_reauth: !!data.needs_reauth,
      key_hint: data.key_hint || '',
      app_url: data.app_url || 'https://qqbot.sparkmaker.online/',
      app_name: data.app_name || 'QBOT',
      application_id: data.application_id || '',
      authorized_at: data.authorized_at || null,
      last_used_at: data.last_used_at || null,
    })
  } catch (e) {
    Object.assign(td, { connected: false, status: 'disconnected', recovery_action: null })
  } finally {
    statusLoading.value = false
  }
}

async function load() {
  loading.value = true
  try {
    const [ovResp, statusResp] = await Promise.all([
      aiChatApi.overview(),
      aiChatApi.tokendanceStatus().catch(() => null),
    ])
    bots.value = (ovResp.data || {}).bots || []
    if (statusResp) {
      const data = statusResp.data || {}
      Object.assign(td, {
        connected: !!data.connected,
        status: data.status || 'disconnected',
        recovery_action: data.recovery_action || null,
        recovery_message: data.recovery_message || '',
        recovery_detail: data.recovery_detail || '',
        needs_reauth: !!data.needs_reauth,
        key_hint: data.key_hint || '',
        app_url: data.app_url || 'https://qqbot.sparkmaker.online/',
        app_name: data.app_name || 'QBOT',
        application_id: data.application_id || '',
        authorized_at: data.authorized_at || null,
        last_used_at: data.last_used_at || null,
      })
    }
  } catch (e) {
    bots.value = []
  } finally {
    loading.value = false
  }
  // 模型名称用于展示旧平台模型/TokenDance 名称，失败不影响页面
  aiChatApi.tokendanceModels().then((resp) => {
    tdModels.value = resp?.data?.items || []
  }).catch(() => {})
}

async function connect() {
  if (connecting.value) return
  connecting.value = true
  try {
    const { data } = await aiChatApi.tokendanceAuthorize()
    if (!data?.authorize_url) throw new Error('未获取到 TokenDance 授权地址')
    window.location.href = data.authorize_url
  } catch (e) {
    message.error(detailText(e?.response?.data?.detail) || e?.message || '发起 TokenDance 授权失败')
    connecting.value = false
  }
}

async function disconnect() {
  if (disconnecting.value) return
  disconnecting.value = true
  try {
    await aiChatApi.tokendanceDisconnect()
    message.success('已断开 TokenDance 连接')
    await loadStatus()
  } catch (e) {
    message.error(detailText(e?.response?.data?.detail) || '断开失败，请稍后重试')
  } finally {
    disconnecting.value = false
  }
}

async function loadPricing() {
  pricingOpen.value = true
  pricingLoading.value = true
  pricingError.value = ''
  pricingText.value = ''
  try {
    const { data } = await aiChatApi.tokendancePricing()
    pricingText.value = data?.markdown || ''
    if (!pricingText.value) pricingError.value = 'TokenDance 返回的价目为空'
  } catch (e) {
    pricingError.value = detailText(e?.response?.data?.detail) || '查询分润价目失败，请稍后重试'
  } finally {
    pricingLoading.value = false
  }
}

async function onTopupPaid() {
  topupOpen.value = false
  message.success('充值已到账，TokenDance 余额已更新，可以继续使用 AI 客服了')
  await loadStatus()
}

const goConfig = (record) => router.push(`/bots/${record.bot_id}/ai`)
const goBots = () => router.push('/bots')

onMounted(async () => {
  // OAuth 回调由后端处理完换 Key 后重定向回这里，只带固定状态码
  const result = route.query.tokendance
  const errorCode = route.query.tokendance_error
  if (result === 'connected') message.success('TokenDance 账号已连接，机器人 AI 可以使用了')
  else if (errorCode) message.error(oauthErrorText(String(errorCode)))
  if (result || errorCode) router.replace({ path: '/ai' })
  await load()
})
</script>

<style scoped>
.ai-index {
  max-width: 1120px;
}
.section {
  margin-bottom: 16px;
  border-radius: 16px;
}
.td-card :deep(.ant-card-head-title) {
  padding-inline: 0;
}
.td-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.td-brand {
  font-weight: 800;
  letter-spacing: 0.02em;
  font-size: 15px;
}
.td-figures {
  display: flex;
  gap: 36px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.td-fig {
  min-width: 150px;
}
.fig-label {
  font-size: 13px;
  color: var(--brand-text-secondary);
  margin-bottom: 4px;
}
.key-hint {
  font-family: 'SFMono-Regular', Consolas, monospace;
  font-size: 15px;
  font-weight: 700;
  color: #146bff;
  word-break: break-all;
}
.fig-value-sm {
  font-size: 14px;
  font-weight: 600;
  color: var(--brand-text);
}
.td-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin: 8px 0 10px;
}
.attribution {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f7f9fc;
  border: 1px solid #edf1f7;
  font-size: 12px;
}
.attribution code {
  padding: 1px 6px;
  border-radius: 4px;
  background: #eaf2ff;
  color: #146bff;
  font-size: 11.5px;
  word-break: break-all;
}
.attr-label {
  font-weight: 600;
  color: var(--brand-text-secondary);
}
.bot-name {
  font-weight: 600;
}
.bot-appid {
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.hint {
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.muted {
  color: var(--brand-text-secondary);
}
.mb {
  margin-bottom: 16px;
}
.legacy-note {
  margin: 4px 2px 20px;
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.pricing-pre {
  margin: 0;
  padding: 14px 16px;
  max-height: 62vh;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  border-radius: 10px;
  background: #f7f9fc;
  border: 1px solid #edf1f7;
  font-size: 13px;
  line-height: 1.75;
  color: var(--brand-text);
  font-family: inherit;
}
.pricing-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
}
</style>
