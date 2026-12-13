<template>
  <div class="quick">
    <PageHeader
      title="快捷添加机器人"
      subtitle="把开放平台那边要做的几件事，按顺序带你走一遍：凭据、回调、白名单，一次配好"
    >
      <template #extra>
        <a-button @click="go('/bots')">返回列表</a-button>
        <a-button type="primary" ghost @click="go('/bots/add')">手动添加</a-button>
      </template>
    </PageHeader>

    <!-- 步骤条：自定义样式，和向导文案一一对应 -->
    <ol class="steps">
      <li
        v-for="(step, idx) in steps"
        :key="step.key"
        class="step"
        :class="{ active: idx === current, done: idx < current, clickable: idx <= maxReached }"
        @click="idx <= maxReached && (current = idx)"
      >
        <span class="step-dot">{{ idx < current ? '✓' : idx + 1 }}</span>
        <span class="step-text">
          <span class="step-title">{{ step.title }}</span>
          <span class="step-hint">{{ step.hint }}</span>
        </span>
        <span v-if="idx < steps.length - 1" class="step-line" />
      </li>
    </ol>

    <a-spin :spinning="loading">
      <!-- 1. 扫码登录 -->
      <a-card v-if="steps[current]?.key === 'login'" :bordered="false" class="panel">
        <div class="panel-title">🔐 QQ 开放平台扫码登录</div>
        <p class="panel-desc">
          请使用<b>本人 QQ</b> 扫码登录 QQ 开放平台，登录后即可看到自己名下的机器人。
        </p>

        <div v-if="data.qq_connect.enabled" class="qr-zone">
          <a-button type="primary" size="large" block @click="openAuthorize">获取登录二维码</a-button>
          <p class="hint">扫码在腾讯域名下完成，本站只会拿到你的 QQ 昵称与 openid。</p>
        </div>
        <div v-else class="qr-zone">
          <a-button type="primary" size="large" block disabled>获取登录二维码</a-button>
          <a-alert
            type="info"
            show-icon
            class="tip"
            message="扫码登录暂未开通"
            :description="data.qq_connect.note"
          />
          <a-button block size="large" class="manual" @click="goManual">
            改为手动填写 AppID / AppSecret
          </a-button>
        </div>

        <div class="foot">
          <a-button type="primary" @click="next">下一步：选择机器人</a-button>
        </div>
      </a-card>

      <!-- 2. 选择机器人 -->
      <a-card v-if="steps[current]?.key === 'choose'" :bordered="false" class="panel">
        <div class="panel-title">选择或填写机器人</div>
        <p class="panel-desc">
          在开放平台「机器人 → 开发设置」里能看到 AppID（一串数字）。
        </p>

        <a-form layout="vertical">
          <a-form-item label="已有的机器人（可选）">
            <a-select
              v-model:value="pickedBotId"
              :options="botOptions"
              allow-clear
              placeholder="从已绑定的机器人里选一个，自动带出 AppID"
              @change="onPickBot"
            />
          </a-form-item>
          <a-form-item label="AppID" required>
            <a-input
              v-model:value="form.appid"
              size="large"
              placeholder="例如 102123456"
              :maxlength="64"
            />
          </a-form-item>
        </a-form>

        <div class="foot">
          <a-button @click="current = 0">上一步</a-button>
          <a-button type="primary" :disabled="!form.appid.trim()" @click="next">
            下一步：获取密钥
          </a-button>
        </div>
      </a-card>

      <!-- 3. 重置密钥 -->
      <a-card v-if="steps[current]?.key === 'secret'" :bordered="false" class="panel">
        <div class="panel-title">拿到 AppSecret</div>
        <p class="panel-desc">
          开放平台的 AppSecret 只在生成时显示一次。看不到旧值就点「重置」，<b>旧密钥会立即失效</b>，
          把新的贴到下面即可。
        </p>

        <a-steps direction="vertical" size="small" class="mini-steps">
          <a-step title="打开开放平台 → 机器人 → 开发设置" />
          <a-step title="点「AppSecret」旁的「重置」，复制新值" />
          <a-step title="粘贴到下面并点「校验凭据」" />
        </a-steps>

        <a-form layout="vertical">
          <a-form-item label="AppSecret" required>
            <a-input-password
              v-model:value="form.secret"
              size="large"
              placeholder="粘贴 AppSecret（不会显示明文）"
              autocomplete="new-password"
            />
          </a-form-item>
        </a-form>

        <a-space wrap>
          <a-button :loading="verifying" @click="verify">校验凭据</a-button>
          <a-button type="link" @click="go('/bots')">我已绑定过，跳过</a-button>
        </a-space>

        <a-alert
          v-if="verifyResult"
          class="tip"
          :type="verifyResult.ok ? 'success' : 'error'"
          show-icon
          :message="verifyResult.message"
        >
          <template v-if="!verifyResult.ok" #description>
            <ul class="tips">
              <li v-for="tip in verifyResult.tips || []" :key="tip">{{ tip }}</li>
            </ul>
          </template>
        </a-alert>

        <div v-if="verifyResult?.ok" class="verified">
          <a-avatar v-if="verifyResult.avatar" :src="verifyResult.avatar" :size="40" />
          <a-avatar v-else :size="40" class="fallback">{{ (verifyResult.name || '?').slice(0, 1) }}</a-avatar>
          <div>
            <div class="v-name">{{ verifyResult.name }}</div>
            <div class="v-sub">凭据可用，可以添加到平台了</div>
          </div>
        </div>

        <div class="foot">
          <a-button @click="current = 1">上一步</a-button>
          <a-button type="primary" :disabled="!form.secret.trim()" @click="next">
            下一步：添加到平台
          </a-button>
        </div>
      </a-card>

      <!-- 4. 添加到平台 -->
      <a-card v-if="steps[current]?.key === 'bind'" :bordered="false" class="panel">
        <div class="panel-title">创建到平台</div>
        <p class="panel-desc">平台会校验凭据、加密保存密钥，并给你一条专属回调地址。</p>

        <a-descriptions bordered size="small" :column="1" class="desc">
          <a-descriptions-item label="AppID">{{ form.appid }}</a-descriptions-item>
          <a-descriptions-item label="机器人">{{ verifyResult?.name || '（校验后显示）' }}</a-descriptions-item>
          <a-descriptions-item label="接入方式">
            <a-radio-group v-model:value="form.transport" size="small">
              <a-radio-button value="websocket">WebSocket（推荐）</a-radio-button>
              <a-radio-button value="webhook">Webhook</a-radio-button>
            </a-radio-group>
          </a-descriptions-item>
        </a-descriptions>

        <a-alert
          v-if="bindError"
          type="error"
          show-icon
          class="tip"
          :message="bindError"
        />

        <div class="foot">
          <a-button @click="current = 2">上一步</a-button>
          <a-button type="primary" :loading="binding" @click="bind">添加到平台</a-button>
        </div>
      </a-card>

      <!-- 5. 配置接入 -->
      <a-card v-if="steps[current]?.key === 'callback'" :bordered="false" class="panel">
        <div class="panel-title">在开放平台填回调与白名单</div>
        <p class="panel-desc">
          复制下面两项到开放平台。回调地址必须是 HTTPS，端口只能是 80 / 443 / 8080 / 8443。
        </p>

        <div class="copy-row">
          <div class="copy-label">回调地址</div>
          <div class="copy-value mono">{{ created?.callback_url || '—' }}</div>
          <a-button size="small" :disabled="!created?.callback_url" @click="copy(created?.callback_url)">
            复制
          </a-button>
        </div>

        <div v-if="data.egress_ip" class="copy-row">
          <div class="copy-label">平台出口 IP</div>
          <div class="copy-value mono">{{ data.egress_ip }}</div>
          <a-button size="small" @click="copy(data.egress_ip)">复制</a-button>
        </div>
        <p v-else class="hint">IP 白名单：如果开放平台要求填 IP，请填服务器的公网 IP（本页未配置展示项）。</p>

        <a-alert
          v-if="created?.callback_ok === false"
          type="warning"
          show-icon
          class="tip"
          :message="created?.callback_hint || '这条回调地址对 QQ 不可用'"
        />

        <ol class="checklist">
          <li v-for="(line, idx) in data.open_platform.steps" :key="idx">{{ line }}</li>
        </ol>

        <div class="foot">
          <a-button @click="current = 3">上一步</a-button>
          <a-button type="primary" @click="next">下一步：检查完成</a-button>
        </div>
      </a-card>

      <!-- 6. 完成 -->
      <a-card v-if="steps[current]?.key === 'done'" :bordered="false" class="panel">
        <div class="panel-title">最后一步：确认回调通了</div>
        <p class="panel-desc">
          在群里 @ 一下机器人（或私聊发一句），平台收到推送就说明配置生效。
        </p>

        <div class="check-box">
          <a-button :loading="checking" @click="runCheck">检查回调</a-button>
          <a-alert
            v-if="checkResult"
            class="tip"
            show-icon
            :type="checkResult.state === 'ok' ? 'success' : 'info'"
            :message="checkResult.advice"
          />
        </div>

        <div class="foot">
          <a-button @click="current = 4">上一步</a-button>
          <a-button type="primary" @click="finish">完成，去看机器人</a-button>
        </div>
      </a-card>
    </a-spin>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import api from '@/api/index'
import { detailText } from '@/api/index'

const router = useRouter()
const loading = ref(false)
const verifying = ref(false)
const binding = ref(false)
const checking = ref(false)

const data = ref({
  steps: [],
  callback: { pattern: '', ok: true, hint: '' },
  egress_ip: '',
  qq_connect: { enabled: false, authorize_url: '', note: '' },
  open_platform: { home: 'https://q.qq.com/', steps: [] },
  counts: { bots: 0 },
})

const form = reactive({
  appid: '',
  secret: '',
  transport: 'websocket',
})

const current = ref(0)
const maxReached = ref(0)
const verifyResult = ref(null)
const created = ref(null)
const bindError = ref('')
const checkResult = ref(null)
const bots = ref([])
const pickedBotId = ref(null)

const steps = computed(() => data.value.steps || [])
const botOptions = computed(() =>
  bots.value.map((b) => ({ value: b.id, label: `${b.remark || b.name || b.appid}（${b.appid}）` }))
)

const go = (path) => router.push(path)
const goManual = () => router.push('/bots/add')

const copy = async (text) => {
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制')
  } catch (e) {
    message.warning('浏览器不允许复制，请手动选中')
  }
}

const openAuthorize = () => {
  if (data.value.qq_connect.authorize_url) window.location.href = data.value.qq_connect.authorize_url
}

const next = () => {
  current.value = Math.min(steps.value.length - 1, current.value + 1)
  maxReached.value = Math.max(maxReached.value, current.value)
}

const load = async () => {
  loading.value = true
  try {
    const { data: res } = await api.get('/v1/quickstart/overview')
    if (res) data.value = res
    const list = await botsApi.list({ limit: 50 })
    bots.value = list.data?.bots || []
  } catch (e) {
    /* 拦截器统一提示 */
  } finally {
    loading.value = false
  }
}

const onPickBot = (botId) => {
  const bot = bots.value.find((b) => b.id === botId)
  if (bot) form.appid = bot.appid
}

const verify = async () => {
  verifying.value = true
  verifyResult.value = null
  try {
    const { data: res } = await api.post('/v1/quickstart/verify', {
      appid: form.appid.trim(),
      secret: form.secret.trim(),
    })
    verifyResult.value = res
  } catch (error) {
    verifyResult.value = {
      ok: false,
      message: detailText(error?.response?.data?.detail) || '校验失败，请稍后重试',
      tips: [],
    }
  } finally {
    verifying.value = false
  }
}

const bind = async () => {
  binding.value = true
  bindError.value = ''
  try {
    const res = await botsApi.create({
      appid: form.appid.trim(),
      secret: form.secret.trim(),
      transport: form.transport,
      skip_verify: false,
    })
    created.value = res.data
    message.success(res.data?.message || '添加成功')
    next()
  } catch (error) {
    bindError.value = detailText(error?.response?.data?.detail) || '添加失败，请检查凭据'
  } finally {
    binding.value = false
  }
}

const runCheck = async () => {
  const botId = created.value?.bot?.id
  if (!botId) {
    message.warning('还没创建机器人')
    return
  }
  checking.value = true
  try {
    const { data: res } = await api.get('/v1/quickstart/check', { params: { bot_id: botId } })
    checkResult.value = res
  } catch (e) {
    message.error('检查失败，请稍后重试')
  } finally {
    checking.value = false
  }
}

const finish = () => {
  const botId = created.value?.bot?.id
  router.push(botId ? `/bots/${botId}` : '/bots')
}

onMounted(load)
</script>

<style scoped>
.quick {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* 步骤条 */
.steps {
  display: flex;
  align-items: flex-start;
  gap: 0;
  list-style: none;
  margin: 0;
  padding: 4px 0 0;
  overflow-x: auto;
}
.step {
  position: relative;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding-right: 26px;
  min-width: 150px;
  flex: 1 1 0;
  opacity: 0.55;
}
.step.clickable {
  cursor: pointer;
}
.step.active,
.step.done {
  opacity: 1;
}
.step-dot {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: #eef2f8;
  color: var(--brand-text-tertiary);
  font-size: 12px;
  font-weight: 800;
  display: grid;
  place-items: center;
  flex: none;
}
.step.active .step-dot {
  background: var(--brand-blue);
  color: #fff;
}
.step.done .step-dot {
  background: #e6f9f0;
  color: #0b8f63;
}
.step-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.step-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--brand-text);
  white-space: nowrap;
}
.step-hint {
  font-size: 11.5px;
  color: var(--brand-text-tertiary);
  margin-top: 2px;
  line-height: 1.5;
}
.step-line {
  position: absolute;
  top: 12px;
  right: 6px;
  width: 16px;
  height: 1px;
  background: var(--brand-border);
}

/* 面板 */
.panel {
  border-radius: 16px;
}
.panel :deep(.ant-card-body) {
  padding: 22px 24px;
}
.panel-title {
  font-size: 16px;
  font-weight: 800;
  color: var(--brand-text);
  margin-bottom: 6px;
}
.panel-desc {
  margin: 0 0 16px;
  font-size: 13px;
  line-height: 1.7;
  color: var(--brand-text-secondary);
}
.qr-zone {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.tip {
  border-radius: 12px;
}
.manual {
  margin-top: 4px;
}
.hint {
  margin: 0;
  font-size: 12px;
  color: var(--brand-text-tertiary);
}
.tips {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12.5px;
  line-height: 1.7;
}
.mini-steps {
  margin: 4px 0 16px;
}
.desc {
  margin-bottom: 16px;
}
.verified {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 14px;
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--brand-surface-muted);
}
.verified .fallback {
  background: var(--brand-blue-soft);
  color: var(--brand-blue);
  font-weight: 700;
}
.v-name {
  font-size: 14px;
  font-weight: 700;
  color: var(--brand-text);
}
.v-sub {
  font-size: 12px;
  color: var(--brand-text-tertiary);
}
.copy-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--brand-border);
  border-radius: 12px;
  margin-bottom: 10px;
}
.copy-label {
  font-size: 12.5px;
  color: var(--brand-text-tertiary);
  flex: none;
  width: 84px;
}
.copy-value {
  flex: 1 1 auto;
  min-width: 0;
  font-size: 12.5px;
  color: var(--brand-text);
  word-break: break-all;
}
.mono {
  font-family: var(--mono, ui-monospace, Consolas, monospace);
}
.checklist {
  margin: 8px 0 0;
  padding-left: 18px;
  font-size: 12.5px;
  line-height: 1.9;
  color: var(--brand-text-secondary);
}
.check-box {
  display: flex;
  flex-direction: column;
  gap: 12px;
  align-items: flex-start;
}
.foot {
  display: flex;
  gap: 10px;
  margin-top: 20px;
}

@media (max-width: 768px) {
  .steps {
    gap: 2px;
  }
  .step {
    min-width: 118px;
    padding-right: 14px;
  }
  .step-hint {
    display: none;
  }
  .panel :deep(.ant-card-body) {
    padding: 16px;
  }
  .copy-row {
    flex-wrap: wrap;
  }
  .copy-label {
    width: auto;
  }
}
</style>
