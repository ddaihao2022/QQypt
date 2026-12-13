<template>
  <div class="add-bot">
    <PageHeader
      title="绑定机器人"
      subtitle="填 QQ 开放平台的 AppID 与 AppSecret；顺手选好这条机器人走 WebSocket 还是 Webhook"
    >
      <template #extra>
        <a-button @click="goBack">返回列表</a-button>
      </template>
    </PageHeader>

    <!-- 绑定成功：按所选通道给出不同的下一步，别让用户自己猜 -->
    <a-card v-if="result" :bordered="false" class="result-card">
      <a-result
        status="success"
        title="绑定成功"
        :sub-title="result.message || '凭据已保存'"
      >
        <template #extra>
          <a-space wrap>
            <a-button type="primary" @click="goDetail">进入详情</a-button>
            <a-button @click="resetForm">再绑一个</a-button>
          </a-space>
        </template>
      </a-result>

      <!-- 只有 Webhook 需要回调地址；WebSocket 是平台主动连网关，不涉及 -->
      <template v-if="boundTransport === 'webhook'">
        <a-divider orientation="left">回调地址（填到 QQ 开放平台）</a-divider>
        <div class="callback-box">
          <span class="callback-url">{{ callbackUrl || '（后端未返回回调地址）' }}</span>
          <a-button size="small" :disabled="!callbackUrl" @click="copyText(callbackUrl)">
            一键复制
          </a-button>
        </div>
        <a-alert
          v-if="callbackUrl && !callbackOk"
          type="warning"
          show-icon
          class="callback-warn"
          message="这个地址现在填到 QQ 后台会失败"
          :description="callbackHint"
        />

        <a-divider orientation="left">三步接上消息</a-divider>
        <a-steps direction="vertical" size="small" :current="-1" class="steps">
          <a-step title="打开 QQ 开放平台，进入你的机器人 → 开发设置">
            <template #description>
              <a href="https://q.qq.com/qqbot" target="_blank" rel="noopener noreferrer">https://q.qq.com/qqbot</a>
            </template>
          </a-step>
          <a-step title="把上面的回调地址填进去">
            <template #description>
              <div>端口只能是 80 / 443 / 8080 / 8443，且必须是 HTTPS。</div>
            </template>
          </a-step>
          <a-step title="点「进入详情」查看验证状态">
            <template #description>
              <div>QQ 会推一次 op=13 校验，通过后详情页显示「回调已验证」，消息链路才算打通。</div>
            </template>
          </a-step>
        </a-steps>
      </template>

      <!-- WebSocket：平台主动连网关，不需要公网回调 -->
      <template v-else>
        <a-alert
          type="info"
          show-icon
          message="这条机器人走 WebSocket，不需要回调地址"
          description="平台已经主动去连 QQ 网关（详见下方状态）。只要开放平台那边把「事件订阅」设为 WebSocket 方式即可。"
        />
        <div class="ws-state">
          <span class="ws-label">当前连接状态</span>
          <a-tag :color="wsStarted ? 'green' : 'orange'">
            {{ wsStarted ? '已发起连接' : '未连上（可到详情页重连看原因）' }}
          </a-tag>
        </div>

        <a-divider orientation="left">两步接上消息</a-divider>
        <a-steps direction="vertical" size="small" :current="-1" class="steps">
          <a-step title="打开 QQ 开放平台 → 你的机器人 → 开发设置">
            <template #description>
              <a href="https://q.qq.com/qqbot" target="_blank" rel="noopener noreferrer">https://q.qq.com/qqbot</a>
            </template>
          </a-step>
          <a-step title="把「事件订阅」改成 WebSocket 方式（并关掉 Webhook 回调地址）">
            <template #description>
              <div>同一个机器人同一时间只能用一种通道，两边不一致消息就进不来。</div>
            </template>
          </a-step>
        </a-steps>
      </template>
    </a-card>

    <!-- 绑定表单 -->
    <a-card v-else :bordered="false">
      <a-alert
        v-if="errorDetail"
        type="error"
        show-icon
        class="error-alert"
        message="绑定失败"
        :description="errorDetail"
      />

      <a-form
        :model="form"
        layout="vertical"
        class="bind-form"
        @finish="handleSubmit"
      >
        <a-form-item
          label="AppID"
          name="appid"
          :rules="[{ required: true, message: '请输入开放平台的 AppID' }]"
        >
          <a-input
            v-model:value="form.appid"
            size="large"
            placeholder="例如 102123456"
            allow-clear
            autocomplete="off"
          />
        </a-form-item>

        <a-form-item
          label="AppSecret"
          name="secret"
          :rules="[
            { required: true, message: '请输入 AppSecret' },
            { min: 8, message: 'AppSecret 至少 8 位' },
          ]"
        >
          <a-input-password
            v-model:value="form.secret"
            size="large"
            placeholder="开放平台「开发设置」里的机器人密钥"
            autocomplete="new-password"
          />
          <template #extra>
            密钥只在平台加密保管，接口只回显脱敏值；签名用的 seed 由后端按官方规则派生。
          </template>
        </a-form-item>

        <a-form-item label="接入方式" name="transport">
          <a-radio-group v-model:value="form.transport" button-style="solid">
            <a-radio-button value="websocket">WebSocket（平台主动连网关）</a-radio-button>
            <a-radio-button value="webhook">Webhook（QQ 回调到平台）</a-radio-button>
          </a-radio-group>
          <template #extra>
            <span v-if="form.transport === 'websocket'">
              推荐。绑定后平台立刻去连 QQ 网关，<strong>不需要公网回调地址</strong>；
              开放平台那边把「事件订阅」也设成 WebSocket 即可。
            </span>
            <span v-else>
              绑定后会给你一条 HTTPS 回调地址，保存成功后才显示，复制填到 QQ 开放平台的「回调地址」里；
              端口只能是 80 / 443 / 8080 / 8443。
            </span>
          </template>
        </a-form-item>

        <a-form-item label="备注（可选）" name="remark">
          <a-input
            v-model:value="form.remark"
            placeholder="留空则自动用机器人真实昵称；填了就按你的叫法显示"
            :maxlength="100"
            show-count
          />
        </a-form-item>

        <a-form-item label="跳过在线校验" name="skip_verify">
          <div class="switch-row">
            <a-switch v-model:checked="form.skip_verify" />
            <span class="switch-hint">
              仅在离线导入时使用：跳过会不校验 AppSecret 是否有效，也不会自动带上机器人昵称头像，
              绑定后再去详情页点「重新校验凭据」即可补上。
            </span>
          </div>
        </a-form-item>

        <a-form-item>
          <a-space>
            <a-button type="primary" html-type="submit" size="large" :loading="loading">
              绑定
            </a-button>
            <a-button size="large" @click="goBack">取消</a-button>
          </a-space>
        </a-form-item>
      </a-form>
    </a-card>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'

const router = useRouter()

const loading = ref(false)
const result = ref(null)
const errorDetail = ref('')

const form = reactive({
  appid: '',
  secret: '',
  remark: '',
  skip_verify: false,
  transport: 'websocket',
})

// 回调地址只在「保存成功」之后才展示：绑定前用户连 AppID 都没确认，
// 提前拼一条出来只会在填错 AppID 时误导他去开放平台填错地址。
const callbackUrl = computed(() => result.value?.callback_url || '')

// 后端判定这个回调地址对 QQ 能不能用（https / 端口 / 是否本机地址）
const callbackOk = computed(() => result.value?.callback_ok !== false)
const callbackHint = computed(() => result.value?.callback_hint || '')

// 以绑定结果里机器人的实际通道为准（后端可能按校验结果调整）
const boundTransport = computed(
  () => result.value?.bot?.transport || form.transport || 'webhook'
)
const wsStarted = computed(() => boundTransport.value === 'websocket' && !!result.value)

// FastAPI 的 detail 可能是字符串、数组（422 校验）或对象，统一转成人能读的文字
const formatDetail = (detail) => {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === 'string') return item
        const loc = Array.isArray(item?.loc) ? item.loc.filter((p) => p !== 'body').join('.') : ''
        return [loc, item?.msg].filter(Boolean).join(': ')
      })
      .filter(Boolean)
      .join('\n')
  }
  if (typeof detail === 'object') {
    return detail.message || detail.msg || JSON.stringify(detail)
  }
  return String(detail)
}

const copyText = async (text) => {
  if (!text) {
    message.warning('没有可复制的内容')
    return
  }
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
    } else {
      // 非 HTTPS 环境（本地调试）走兜底方案
      const el = document.createElement('textarea')
      el.value = text
      el.style.position = 'fixed'
      el.style.opacity = '0'
      document.body.appendChild(el)
      el.select()
      document.execCommand('copy')
      document.body.removeChild(el)
    }
    message.success('回调地址已复制')
  } catch (error) {
    message.error('复制失败，请手动选中复制')
  }
}

const handleSubmit = async () => {
  loading.value = true
  errorDetail.value = ''
  try {
    // 只在需要时带 skip_verify，避免后端把 undefined 当成 true
    const payload = {
      appid: form.appid.trim(),
      secret: form.secret.trim(),
      remark: form.remark.trim() || null,
      skip_verify: !!form.skip_verify,
      transport: form.transport,
    }
    const res = await botsApi.bind(payload)
    const data = res.data || {}
    result.value = data
    message.success(data.message || '绑定成功')
  } catch (error) {
    const detail = formatDetail(error?.response?.data?.detail)
    if (detail) {
      // 后端会给出「AppSecret 必须是 32 字节」「凭据校验失败：…」这类具体原因，原样展示
      errorDetail.value = detail
    } else if (!error?.response) {
      message.error('绑定失败，请检查网络后重试')
    } else {
      message.error('绑定失败')
    }
  } finally {
    loading.value = false
  }
}

const resetForm = () => {
  result.value = null
  errorDetail.value = ''
  form.appid = ''
  form.secret = ''
  form.remark = ''
  form.skip_verify = false
  form.transport = 'websocket'
}

const goBack = () => router.push('/bots')
const goDetail = () => {
  const id = result.value?.bot?.id
  if (id) router.push(`/bots/${id}`)
  else router.push('/bots')
}
</script>

<style scoped>
.bind-form {
  max-width: 640px;
}

.switch-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.switch-hint {
  color: var(--apple-text-tertiary);
  font-size: 13px;
  line-height: 1.6;
}

.error-alert {
  max-width: 720px;
  margin-bottom: 20px;
  white-space: pre-wrap;
}

.result-card :deep(.ant-result) {
  padding: 16px 0 8px;
}

.callback-box {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 14px;
  background: var(--apple-bg);
  border: 1px dashed var(--apple-border);
  border-radius: 8px;
}

.callback-url {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 13px;
  word-break: break-all;
  color: var(--apple-text);
}

.callback-warn {
  margin-top: 10px;
}

.steps {
  max-width: 820px;
}

.ws-state {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
}

.ws-label {
  font-size: 13px;
  color: var(--apple-text-tertiary);
}
</style>
