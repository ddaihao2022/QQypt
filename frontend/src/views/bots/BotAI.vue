<template>
  <div class="bot-ai">
    <PageHeader
      title="AI 对话"
      subtitle="打开开关后，群里 @ 机器人、或私聊它，就会用平台模型自动回复；按 token 扣额度，不占消息套餐额度"
    />

    <a-spin :spinning="loading">
      <a-alert
        v-if="creditBalance <= 0"
        type="warning"
        show-icon
        class="credit-alert"
        message="AI 额度不足"
        description="当前余额为 0，机器人不会回复。额度是按 token 消耗的预付额度，和消息条数套餐是两回事。"
      >
        <template #action>
          <a-button size="small" type="primary" @click="goBuy">去购买额度</a-button>
        </template>
      </a-alert>

      <a-card :bordered="false" class="section">
        <div class="balance-row">
          <div>
            <div class="balance-label">当前 AI 额度</div>
            <div class="balance-value">{{ formatTokens(creditBalance) }} <span>token</span></div>
          </div>
          <a-space>
            <a-button @click="goBuy">购买额度</a-button>
            <a-button @click="goUsage">用量明细</a-button>
          </a-space>
        </div>
      </a-card>

      <a-card :bordered="false" class="section">
        <a-form layout="vertical" :model="form">
          <a-form-item label="启用 AI 对话">
            <a-switch v-model:checked="form.enabled" />
            <span class="hint">
              开启后优先级高于插件。如果你已经装了聊天类插件，建议先卸载，否则会重复消耗额度。
            </span>
          </a-form-item>

          <a-form-item label="模型">
            <a-select
              v-model:value="form.model_code"
              placeholder="选择模型"
              style="max-width: 320px"
              allow-clear
            >
              <a-select-option v-for="m in models" :key="m.code" :value="m.code">
                {{ m.name }}
              </a-select-option>
            </a-select>
            <span class="hint">不选就用平台第一个启用的模型。</span>
          </a-form-item>

          <a-form-item label="角色设定">
            <div class="persona-row">
              <a-select
                v-model:value="personaCode"
                placeholder="选个人设模板，一键填充"
                style="width: 280px"
                allow-clear
                @change="applyPersona"
              >
                <a-select-opt-group label="业务场景">
                  <a-select-option
                    v-for="p in businessPersonas"
                    :key="p.code"
                    :value="p.code"
                  >
                    {{ p.icon }} {{ p.name }}
                  </a-select-option>
                </a-select-opt-group>
                <a-select-opt-group label="角色扮演">
                  <a-select-option
                    v-for="p in roleplayPersonas"
                    :key="p.code"
                    :value="p.code"
                  >
                    {{ p.icon }} {{ p.name }}
                  </a-select-option>
                </a-select-opt-group>
              </a-select>
              <span class="hint">{{ personaHint }}</span>
            </div>
            <a-textarea
              v-model:value="form.system_prompt"
              :rows="6"
              placeholder="例：你是「XX平台」的客服助手，回答简洁，先给结论再给步骤；不确定的内容直接说不知道，不要编造。"
            />
          </a-form-item>

          <a-form-item label="知识库">
            <div class="kb-head">
              <a-switch :checked="form.knowledge_enabled" @change="toggleKnowledge" />
              <span :class="['kb-state', form.knowledge_enabled ? 'on' : 'off']">
                {{ form.knowledge_enabled ? '已启用' : '未启用' }}
              </span>
              <span v-if="form.knowledge_enabled" class="kb-mode">
                当前 {{ totalChars.toLocaleString() }} 字 ·
                {{ totalChars > fullInjectLimit ? '关键词检索模式' : '全量拼接模式' }}
              </span>
            </div>
            <div v-if="!form.knowledge_enabled" class="kb-off-tip">
              未启用时知识库内容<b>不会</b>发给模型，不产生额外消耗。开启前请确认下方提醒。
            </div>

            <a-upload
              :custom-request="uploadFile"
              :show-upload-list="false"
              :accept="acceptTypes"
              :disabled="uploading || !form.knowledge_enabled"
            >
              <a-button :loading="uploading" :disabled="!form.knowledge_enabled">
                <UploadOutlined />
                上传文件
              </a-button>
            </a-upload>
            <span class="hint">支持 {{ acceptLabel }}，单文件 ≤ 5MB</span>

            <div v-if="kbFiles.length" class="kb-list">
              <div v-for="f in kbFiles" :key="f.id" class="kb-item">
                <FileTextOutlined class="kb-icon" />
                <span class="kb-name">{{ f.filename }}</span>
                <span class="kb-meta">{{ f.chars.toLocaleString() }} 字</span>
                <a class="kb-del" @click="removeKb(f)">删除</a>
              </div>
              <div class="kb-total">共 {{ kbFiles.length }} 个文件 · {{ totalChars.toLocaleString() }} 字</div>
            </div>
            <div v-else-if="!kbLoading" class="kb-empty">还没有上传文件</div>
          </a-form-item>

          <a-form-item label="补充说明（可选）">
            <a-textarea
              v-model:value="form.knowledge"
              :rows="4"
              placeholder="手写几条临时说明，会排在文件内容前面。比如「营业时间 9:00-18:00」"
            />
            <span class="hint">文件里的内容是主体，这里只放零散补充</span>
          </a-form-item>

          <a-row :gutter="16">
            <a-col :xs="24" :md="12">
              <a-form-item label="生效场景">
                <a-checkbox-group v-model:value="sceneList">
                  <a-checkbox value="group">群聊</a-checkbox>
                  <a-checkbox value="c2c">私聊</a-checkbox>
                </a-checkbox-group>
              </a-form-item>
            </a-col>
            <a-col :xs="24" :md="12">
              <a-form-item label="记忆轮数">
                <a-input-number v-model:value="form.context_turns" :min="0" :max="20" />
                <span class="hint">0 表示不记上下文，每次都是新对话。</span>
              </a-form-item>
            </a-col>
          </a-row>

          <a-form-item label="私聊流式输出">
            <a-switch
              :checked="form.stream_mode !== 'off'"
              @change="(v) => (form.stream_mode = v ? 'auto' : 'off')"
            />
            <div class="hint block-hint">
              打开后，<b>单聊</b>用官方 <code>/v2/users/{openid}/stream_messages</code>
              逐字刷新；<b>群聊始终一次性发送</b>——官方群消息接口明确不支持流式参数。
              流式是一整条消息多个分片，消息额度仍按 1 条计。
            </div>
          </a-form-item>

          <a-row :gutter="16">
            <a-col :xs="24" :md="8">
              <a-form-item label="单次回复上限">
                <a-input-number v-model:value="form.max_tokens" :min="64" :max="4000" :step="64" />
                <span class="hint">越大越啰嗦，也越贵。</span>
              </a-form-item>
            </a-col>
            <a-col :xs="24" :md="8">
              <a-form-item label="随机性">
                <a-slider v-model:value="form.temperature" :min="0" :max="2" :step="0.1" />
                <span class="hint">{{ form.temperature }} · 客服建议 0.3–0.7</span>
              </a-form-item>
            </a-col>
            <a-col :xs="24" :md="8">
              <a-form-item label="输入截断">
                <a-input-number v-model:value="form.max_input_chars" :min="10" :max="4000" />
                <span class="hint">超长消息只取前这么多字，防止一条烧掉几万 token。</span>
              </a-form-item>
            </a-col>
          </a-row>

          <a-divider orientation="left">限额</a-divider>

          <a-row :gutter="16">
            <a-col :xs="24" :md="8">
              <a-form-item label="单用户每天上限">
                <a-input-number v-model:value="form.per_user_daily" :min="0" :max="10000" />
                <span class="hint">0 为不限。</span>
              </a-form-item>
            </a-col>
            <a-col :xs="24" :md="8">
              <a-form-item label="每分钟上限">
                <a-input-number v-model:value="form.per_bot_minute" :min="0" :max="600" />
                <span class="hint">整台机器人的频控，0 为不限。</span>
              </a-form-item>
            </a-col>
          </a-row>

          <a-form-item label="话题边界">
            <div class="policy-box">
              <div class="policy-title">
                <SafetyCertificateOutlined />
                已内置敏感话题保护（平台统一，不可关闭）
              </div>
              <div class="policy-body">
                成本、毛利、利润、进货价、底价、内部决策、商业机密、其他客户信息、员工薪资、服务器配置、数据库、密钥、源码
                —— 问到这些时，AI 统一回答「这块不方便对外说明，具体可以联系客服了解」，
                <b>即使知识库里有这些内容也不会念出来</b>。
              </div>
            </div>
          </a-form-item>

          <a-divider orientation="left">兜底话术</a-divider>

          <a-form-item label="每日上限话术">
            <a-input v-model:value="form.fallback" placeholder="今天的对话次数用完啦，明天再来找我吧。" />
          </a-form-item>
          <a-form-item label="上游故障话术">
            <a-input v-model:value="form.error_text" placeholder="AI 暂时不可用，稍等一下再试。" />
          </a-form-item>
          <a-form-item label="内容拦截话术">
            <a-input
              v-model:value="form.blocked_text"
              placeholder="抱歉，这个问题的回答里有不合适的内容，换个问法我再试试。"
            />
            <span class="hint">
              AI 回复命中「平台敏感词」或「机器人屏蔽词」时，发这句话替代原内容；留空用平台默认
            </span>
          </a-form-item>
          <a-form-item label="开场白（可选）">
            <a-input v-model:value="form.greeting" placeholder="每次新对话开头加一句，只在第一轮出现。" />
          </a-form-item>

          <a-space>
            <a-button type="primary" :loading="saving" @click="save">保存配置</a-button>
            <a-button :disabled="!form.enabled" @click="scrollToTest">去试跑</a-button>
          </a-space>
        </a-form>
      </a-card>

      <a-card :bordered="false" class="section" ref="testCard">
        <template #title>试跑</template>
        <template #extra>
          <span class="hint">不扣额度，每分钟最多 5 次</span>
        </template>

        <a-space direction="vertical" style="width: 100%" :size="12">
          <a-textarea
            v-model:value="testInput"
            :rows="3"
            placeholder="输入一句用户可能会问的话，看看机器人会怎么答"
          />
          <a-space>
            <a-button type="primary" :loading="testing" :disabled="streaming" @click="runTest">
              发送测试
            </a-button>
            <a-button :loading="streaming" :disabled="testing" @click="runStreamTest">
              流式试跑
            </a-button>
            <span class="hint">流式只在平台内看效果；QQ 消息发出去就定稿，改不了</span>
          </a-space>

          <div v-if="streamText" class="answer-box">
            {{ streamText }}<span v-if="streaming" class="cursor">▍</span>
          </div>

          <a-descriptions
            v-if="testResult"
            bordered
            size="small"
            :column="2"
            :title="testResult.ok ? '回复成功' : '调用失败'"
          >
            <a-descriptions-item label="耗时">{{ testResult.latency_ms }} ms</a-descriptions-item>
            <a-descriptions-item label="模型">{{ testResult.model || '—' }}</a-descriptions-item>
            <a-descriptions-item label="输入 token">{{ testResult.tokens_in }}</a-descriptions-item>
            <a-descriptions-item label="输出 token">{{ testResult.tokens_out }}</a-descriptions-item>
            <a-descriptions-item label="折合消耗" :span="2">
              {{ testResult.cost_tokens }} token
              <span class="hint">（正式调用会扣这么多）</span>
            </a-descriptions-item>
          </a-descriptions>

          <a-alert
            v-if="testResult && !testResult.ok"
            type="error"
            show-icon
            :message="testResult.error"
          />

          <div v-if="testResult && testResult.ok && !streamText" class="answer-box">
            {{ testResult.answer }}
          </div>

          <a-collapse v-if="testResult && testResult.system_prompt">
            <a-collapse-panel key="sys" header="看看实际拼出来的系统提示词">
              <pre class="sys-prompt">{{ testResult.system_prompt }}</pre>
            </a-collapse-panel>
          </a-collapse>
        </a-space>
      </a-card>
    </a-spin>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, nextTick, h } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { FileTextOutlined, SafetyCertificateOutlined, UploadOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { detailText } from '@/api'
import { useAuthStore } from '@/stores/auth'
import { aiChatApi, formatTokens } from '@/api/aiChat'

const route = useRoute()
const router = useRouter()
// 渲染冒烟（SSR）里没有 router 环境，useRoute() 可能是 undefined，取值要容错
const botId = Number(route?.params?.id || 0)

const loading = ref(false)
const saving = ref(false)
const testing = ref(false)
const streaming = ref(false)
const streamText = ref('')
const models = ref([])
const creditBalance = ref(0)
const testInput = ref('')
const testResult = ref(null)
const testCard = ref(null)

// 人设模板
const personas = ref([])
const personaCode = ref(undefined)
const businessPersonas = computed(() =>
  personas.value.filter((p) => (p.category || 'business') === 'business')
)
const roleplayPersonas = computed(() =>
  personas.value.filter((p) => p.category === 'roleplay')
)
const personaHint = computed(() => {
  const p = personas.value.find((x) => x.code === personaCode.value)
  return p ? p.desc : '模板只是起点，选中后可以随便改'
})

// 知识库文件
const kbFiles = ref([])
const kbLoading = ref(false)
const uploading = ref(false)
const totalChars = ref(0)
const acceptTypes = '.txt,.md,.markdown,.csv,.json,.yml,.yaml,.pdf,.docx,.xlsx'
const acceptLabel = 'txt / md / csv / json / pdf / docx / xlsx'
//: 和后端 knowledge_rag.FULL_INJECT_LIMIT 保持一致：超过它就走检索
const fullInjectLimit = 8000

/** 开知识库要花更多 token，必须让人明确点一次同意 */
function toggleKnowledge(checked) {
  if (!checked) {
    form.knowledge_enabled = false
    return
  }

  const chars = totalChars.value
  const modeText =
    chars > fullInjectLimit
      ? `当前资料 ${chars.toLocaleString()} 字，已超过 ${fullInjectLimit.toLocaleString()} 字阈值：` +
        `会走「关键词检索」，每轮只发送命中的几段，消耗相对可控，但可能漏掉部分资料。`
      : `当前资料 ${chars.toLocaleString()} 字，未超过 ${fullInjectLimit.toLocaleString()} 字阈值：` +
        `会全量拼进提示词，每一轮对话的输入都要多带这么多字。`

  Modal.confirm({
    title: '⚠️ 启用知识库会显著增加 token 消耗',
    width: 500,
    okText: '我已知晓，启用',
    okType: 'danger',
    cancelText: '先不开',
    content: h('div', { style: 'line-height:1.9;font-size:13px' }, [
      h(
        'p',
        { style: 'margin:0 0 10px' },
        '开启后，每一轮对话都会把知识库内容一并发给模型。按当前模型定价，额度消耗通常是原来的 5–10 倍。'
      ),
      h('p', { style: 'margin:0 0 10px;color:#f59e0b;font-weight:600' }, modeText),
      h(
        'p',
        { style: 'margin:0;color:#5b6472' },
        '建议：只保留真正会被问到的资料。不用的文件删掉，消耗立刻降下来。'
      ),
    ]),
    onOk: () => {
      form.knowledge_enabled = true
      message.success('已启用知识库，记得点「保存配置」')
    },
  })
}

const form = reactive({
  enabled: false,
  model_code: undefined,
  system_prompt: '',
  knowledge: '',
  greeting: '',
  fallback: '',
  error_text: '',
  blocked_text: '',
  scenes: 'group,c2c',
  stream_mode: 'auto',
  knowledge_enabled: false,
  context_turns: 6,
  max_tokens: 800,
  temperature: 0.7,
  per_user_daily: 100,
  per_bot_minute: 20,
  max_input_chars: 500,
})

const sceneList = computed({
  get: () => (form.scenes || '').split(',').filter(Boolean),
  set: (value) => {
    form.scenes = (value || []).join(',')
  },
})

async function load() {
  loading.value = true
  try {
    const [cfgResp, modelResp, personaResp] = await Promise.all([
      aiChatApi.getConfig(botId),
      aiChatApi.models(),
      aiChatApi.personas(),
    ])
    Object.assign(form, cfgResp.data)
    creditBalance.value = cfgResp.data.credit_balance || 0
    models.value = modelResp.data || []
    personas.value = personaResp.data || []
  } finally {
    loading.value = false
  }
  // 知识库单独拉，失败了不该挡住整个页面
  loadKnowledge()
}

async function loadKnowledge() {
  kbLoading.value = true
  try {
    const { data } = await aiChatApi.listKnowledge(botId)
    kbFiles.value = data.items || []
    totalChars.value = data.total_chars || 0
  } catch (e) {
    kbFiles.value = []
  } finally {
    kbLoading.value = false
  }
}

function applyPersona(code) {
  const p = personas.value.find((x) => x.code === code)
  if (!p) return
  form.system_prompt = p.prompt
  message.success(`已填入「${p.name}」模板，可以继续改`)
}

async function uploadFile({ file }) {
  uploading.value = true
  try {
    const { data } = await aiChatApi.uploadKnowledge(botId, file)
    message.success(`已添加「${data.filename}」（${data.chars.toLocaleString()} 字）`)
    await loadKnowledge()
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '上传失败')
  } finally {
    uploading.value = false
  }
}

async function removeKb(f) {
  try {
    await aiChatApi.deleteKnowledge(botId, f.id)
    message.success('已删除')
    await loadKnowledge()
  } catch (e) {
    message.error('删除失败')
  }
}

async function save() {
  saving.value = true
  try {
    const resp = await aiChatApi.saveConfig(botId, {
      enabled: form.enabled,
      model_code: form.model_code || null,
      system_prompt: form.system_prompt,
      knowledge: form.knowledge,
      greeting: form.greeting,
      fallback: form.fallback,
      error_text: form.error_text,
      blocked_text: form.blocked_text,
      knowledge_enabled: form.knowledge_enabled,
      scenes: form.scenes || 'group,c2c',
      stream_mode: form.stream_mode || 'auto',
      context_turns: form.context_turns,
      max_tokens: form.max_tokens,
      temperature: form.temperature,
      per_user_daily: form.per_user_daily,
      per_bot_minute: form.per_bot_minute,
      max_input_chars: form.max_input_chars,
    })
    creditBalance.value = resp.data.credit_balance || creditBalance.value
    message.success(form.enabled ? '已保存，机器人现在会用 AI 回复了' : '已保存，AI 对话已关闭')
  } finally {
    saving.value = false
  }
}

async function runTest() {
  if (!testInput.value.trim()) {
    message.warning('先输入一句测试内容')
    return
  }
  testing.value = true
  testResult.value = null
  try {
    const resp = await aiChatApi.test(botId, testInput.value.trim())
    testResult.value = resp.data
  } finally {
    testing.value = false
  }
}

function scrollToTest() {
  nextTick(() => {
    const el = testCard.value?.$el || testCard.value
    el?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  })
}

/* ------------------------------ 流式试跑 ------------------------------ */
// 用 fetch + ReadableStream 手解 SSE：POST 用不了 EventSource，
// 而且这里要带 Authorization 头，EventSource 也不支持自定义头。
async function runStreamTest() {
  if (!testInput.value.trim()) {
    message.warning('先输入一句测试内容')
    return
  }
  const auth = useAuthStore()
  streaming.value = true
  streamText.value = ''
  testResult.value = null
  try {
    const resp = await fetch(`/api/v1/bots/${botId}/ai/test/stream`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${auth.token}`,
      },
      body: JSON.stringify({ text: testInput.value.trim() }),
    })

    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}))
      throw new Error(detailText(err?.detail) || `HTTP ${resp.status}`)
    }

    const reader = resp.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      const parts = buffer.split('\n\n')
      buffer = parts.pop() || ''

      for (const part of parts) {
        const line = part.trim()
        if (!line.startsWith('data:')) continue
        let evt
        try {
          evt = JSON.parse(line.slice(5).trim())
        } catch (e) {
          continue
        }
        if (evt.type === 'delta') {
          streamText.value += evt.text
        } else if (evt.type === 'done') {
          // 结束后交给上面的统计表 + 正文块显示，避免两处重复
          testResult.value = {
            ok: true,
            answer: evt.text,
            error: '',
            model: '',
            model_code: '',
            tokens_in: evt.tokens_in || 0,
            tokens_out: evt.tokens_out || 0,
            cost_tokens: (evt.tokens_in || 0) + (evt.tokens_out || 0) * 3,
            latency_ms: 0,
            system_prompt: '',
          }
          streamText.value = ''
        } else if (evt.type === 'error') {
          message.error(evt.message || '生成失败')
        }
      }
    }
  } catch (e) {
    message.error(e.message || '流式试跑失败')
  } finally {
    streaming.value = false
  }
}

const goBuy = () => router?.push('/billing/ai')
const goUsage = () => router?.push({ path: '/billing/ai', query: { tab: 'logs' } })

onMounted(load)
</script>

<style scoped>
.bot-ai {
  max-width: 960px;
}
.credit-alert {
  margin-bottom: 16px;
}
.section {
  margin-bottom: 16px;
  border-radius: 16px;
}
.balance-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.balance-label {
  font-size: 13px;
  color: var(--brand-text-secondary);
  margin-bottom: 4px;
}
.balance-value {
  font-size: 28px;
  font-weight: 800;
  letter-spacing: -0.03em;
  font-variant-numeric: tabular-nums;
}
.balance-value span {
  font-size: 13px;
  font-weight: 500;
  color: var(--brand-text-secondary);
  letter-spacing: 0;
}
.hint {
  margin-left: 8px;
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.answer-box {
  white-space: pre-wrap;
  line-height: 1.7;
  padding: 14px 16px;
  border-radius: 12px;
  background: var(--brand-surface, #f6f8fb);
  border: 1px solid #edf1f7;
}
.cursor {
  display: inline-block;
  margin-left: 2px;
  animation: blink 1s step-end infinite;
}
@keyframes blink {
  50% {
    opacity: 0;
  }
}
.sys-prompt {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12px;
  line-height: 1.6;
  color: var(--brand-text-secondary);
}
.persona-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}
.kb-list {
  margin-top: 10px;
  border: 1px solid #edf1f7;
  border-radius: 10px;
  overflow: hidden;
}
.kb-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border-bottom: 1px solid #f2f5f9;
  font-size: 13px;
}
.kb-item:last-of-type {
  border-bottom: none;
}
.kb-icon {
  color: var(--brand-text-secondary);
  flex-shrink: 0;
}
.kb-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kb-meta {
  font-size: 12px;
  color: var(--brand-text-secondary);
  font-variant-numeric: tabular-nums;
}
.kb-del {
  font-size: 12px;
  color: #ef4444;
}
.kb-total {
  padding: 6px 12px;
  font-size: 12px;
  color: var(--brand-text-secondary);
  background: #fafbfd;
}
.kb-empty {
  margin-top: 8px;
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.kb-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 6px;
  flex-wrap: wrap;
}
.kb-state {
  font-size: 13px;
  font-weight: 600;
}
.kb-state.on {
  color: #10b981;
}
.kb-state.off {
  color: var(--brand-text-secondary);
}
.kb-mode {
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.kb-off-tip {
  margin-bottom: 10px;
  padding: 8px 12px;
  border-radius: 8px;
  background: #fff8e6;
  border: 1px solid #ffe4b3;
  font-size: 12.5px;
  line-height: 1.7;
  color: #8a6d3b;
}
.policy-box {
  padding: 12px 14px;
  border-radius: 10px;
  background: #f0f7ff;
  border: 1px solid #d6e6ff;
}
.policy-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: #146bff;
  margin-bottom: 6px;
}
.policy-body {
  font-size: 12.5px;
  line-height: 1.75;
  color: #4a5566;
}
</style>
