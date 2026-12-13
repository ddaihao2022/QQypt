<template>
  <div class="keyword-list">
    <!-- 机器人选择 + 操作 -->
    <PageHeader
      title="快捷回复"
      subtitle="命中关键词后自动回复；优先级数值越大越先命中，场景留空表示群聊、单聊、频道全部生效"
    >
      <template #extra>
        <a-select
          v-model:value="botId"
          :loading="botsLoading"
          :options="botOptions"
          show-search
          option-filter-prop="label"
          placeholder="选择机器人"
          style="width: 240px"
          @change="onBotChange"
        />
        <a-button :loading="botsLoading" @click="fetchBots">
          <template #icon><ReloadOutlined /></template>
          刷新
        </a-button>
        <a-button type="primary" :disabled="!botId" @click="openCreate">
          <template #icon><PlusOutlined /></template>
          新增规则
        </a-button>
      </template>
    </PageHeader>

    <a-alert
      class="head-tip"
      type="info"
      show-icon
      message="回复类型决定发送的 msg_type：纯文本=0、Markdown=2、ARK=3、图文卡片=8。"
      description="Markdown 与卡片需要配合「附加参数」（按钮 keyboard / 卡片 card）。"
    />

    <!-- 没有机器人时的空状态 -->
    <a-card v-if="!botsLoading && !bots.length" :bordered="false">
      <a-empty description="还没有绑定机器人，快捷回复规则是挂在机器人身上的，先绑定一个再来配置">
        <a-button type="primary" @click="goAddBot">去绑定机器人</a-button>
      </a-empty>
    </a-card>

    <a-row v-else :gutter="16">
      <!-- 左：规则列表 -->
      <a-col :xs="24" :xl="15">
        <a-card :bordered="false">
          <template #title>
            快捷回复规则
            <span class="count">共 {{ rows.length }} 条</span>
          </template>
          <template #extra>
            <a-button size="small" :loading="loading" @click="fetchRows">刷新列表</a-button>
          </template>

          <a-table
            :columns="columns"
            :data-source="rows"
            :loading="loading"
            :pagination="false"
            :scroll="{ x: 1040 }"
            row-key="id"
            size="middle"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'keyword'">
                <div class="cell-keyword">
                  <span class="kw">{{ record.keyword }}</span>
                  <span v-if="record.note" class="kw-note">{{ record.note }}</span>
                </div>
              </template>

              <template v-else-if="column.key === 'match_type'">
                <a-tag :color="matchTypeColor(record.match_type)">
                  {{ matchTypeLabel(record.match_type) }}
                </a-tag>
              </template>

              <template v-else-if="column.key === 'reply_kind'">
                <a-tag>{{ replyKindLabel(record.reply_kind) }}</a-tag>
              </template>

              <template v-else-if="column.key === 'reply'">
                <a-tooltip :title="record.reply">
                  <span class="reply-preview">{{ record.reply }}</span>
                </a-tooltip>
              </template>

              <template v-else-if="column.key === 'scenes'">
                <a-tag v-if="!parseScenes(record.scenes).length" color="default">全部</a-tag>
                <a-tag v-for="scene in parseScenes(record.scenes)" :key="scene" color="blue">
                  {{ sceneLabel(scene) }}
                </a-tag>
              </template>

              <template v-else-if="column.key === 'enabled'">
                <a-switch
                  v-model:checked="record.enabled"
                  size="small"
                  checked-children="启用"
                  un-checked-children="停用"
                  @change="toggleEnabled(record)"
                />
              </template>

              <template v-else-if="column.key === 'action'">
                <a-space :size="4">
                  <a-button type="link" size="small" @click="openEdit(record)">编辑</a-button>
                  <a-popconfirm
                    title="删除后不可恢复，确定删除这条规则？"
                    ok-text="删除"
                    cancel-text="取消"
                    @confirm="handleDelete(record)"
                  >
                    <a-button type="link" size="small" danger>删除</a-button>
                  </a-popconfirm>
                </a-space>
              </template>
            </template>
          </a-table>

          <a-empty
            v-if="!loading && !rows.length && botId"
            class="table-empty"
            description="这个机器人还没有快捷回复规则，点右上角「新增规则」建第一条"
          />
        </a-card>
      </a-col>

      <!-- 右：规则测试 -->
      <a-col :xs="24" :xl="9">
        <a-card :bordered="false" title="规则测试">
          <template #extra>
            <span class="panel-hint">走线上同一套判定逻辑</span>
          </template>

          <a-form layout="vertical">
            <a-form-item label="模拟用户发来的一句话">
              <a-textarea
                v-model:value="testText"
                :rows="3"
                :disabled="!botId"
                placeholder="例如：在吗？帮我查下订单"
              />
            </a-form-item>

            <a-form-item label="场景">
              <a-radio-group v-model:value="testScene" :disabled="!botId" size="small">
                <a-radio-button value="group">群聊</a-radio-button>
                <a-radio-button value="c2c">单聊</a-radio-button>
                <a-radio-button value="channel">频道</a-radio-button>
              </a-radio-group>
            </a-form-item>

            <a-button type="primary" block :loading="testing" :disabled="!botId" @click="runTest">
              <template #icon><ThunderboltOutlined /></template>
              测试这段话
            </a-button>
          </a-form>

          <a-divider style="margin: 16px 0" />

          <div v-if="testResult" class="test-result">
            <div class="hit-source">
              <span class="hit-label">命中来源</span>
              <a-tag :color="hitSource.color">{{ hitSource.text }}</a-tag>
            </div>

            <a-descriptions :column="1" size="small" bordered>
              <a-descriptions-item label="过滤前">
                <span class="mono">{{ testText.trim() || '（空）' }}</span>
              </a-descriptions-item>
              <a-descriptions-item label="过滤后">
                <span class="mono">{{ testResult.filtered_text || '（空）' }}</span>
                <a-tag v-if="testResult.blocked" color="red" class="inline-tag">整条丢弃</a-tag>
                <a-tag v-else-if="textChanged" color="orange" class="inline-tag">已替换，继续匹配</a-tag>
                <a-tag v-else class="inline-tag">原样</a-tag>
              </a-descriptions-item>
              <a-descriptions-item label="快捷回复">
                <a-tag :color="testResult.matched ? 'blue' : 'default'">
                  {{ testResult.matched ? '命中，将回复' : '未命中任何规则' }}
                </a-tag>
              </a-descriptions-item>
              <a-descriptions-item v-if="testResult.matched" label="命中规则">
                <span class="mono">
                  #{{ testResult.reply_id }} · {{ testResult.keyword }} ·
                  {{ replyKindLabel(testResult.reply_kind) }}
                </span>
              </a-descriptions-item>
              <a-descriptions-item v-if="testResult.matched" label="将发送">
                <pre class="reply-block">{{ testResult.reply }}</pre>
              </a-descriptions-item>
            </a-descriptions>

            <div class="trace-title">
              判定过程
              <span class="count">（{{ traceLines.length }} 步）</span>
            </div>
            <ol v-if="traceLines.length" class="trace-list">
              <li v-for="(line, index) in traceLines" :key="index">{{ line }}</li>
            </ol>
            <a-empty v-else description="本次没有任何规则参与判定" :image="false" />
          </div>

          <a-empty
            v-else
            description="输入一句话点「测试这段话」，这里按顺序显示每条规则的判定过程"
          />
        </a-card>
      </a-col>
    </a-row>

    <!-- 新增 / 编辑 -->
    <a-modal
      v-model:open="modalOpen"
      :title="editingId ? `编辑规则 #${editingId}` : '新增快捷回复规则'"
      :confirm-loading="saving"
      width="760px"
      ok-text="保存"
      cancel-text="取消"
      destroy-on-close
      @ok="submitForm"
    >
      <a-form ref="formRef" :model="form" :rules="formRules" :label-col="{ span: 5 }" :wrapper-col="{ span: 19 }">
        <a-form-item label="关键词" name="keyword">
          <a-input
            v-model:value="form.keyword"
            :status="regexError ? 'error' : ''"
            :placeholder="form.match_type === 'regex' ? '例如：^(在吗|你好)$' : '例如：价格'"
            allow-clear
          />
          <div v-if="regexError" class="field-error">{{ regexError }}</div>
          <div v-else-if="form.match_type === 'regex'" class="field-ok">正则语法校验通过</div>
          <div v-else-if="form.match_type === 'at_only'" class="field-hint">
            只 @ 机器人就回，关键词留个占位内容即可（例如「at」）。
          </div>
        </a-form-item>

        <a-form-item label="匹配方式" name="match_type">
          <a-select v-model:value="form.match_type" :options="matchTypeOptions" />
        </a-form-item>

        <a-form-item label="回复类型" name="reply_kind">
          <a-select v-model:value="form.reply_kind" :options="replyKindOptions" />
        </a-form-item>

        <a-form-item label="回复内容" name="reply">
          <a-textarea
            v-model:value="form.reply"
            :rows="5"
            :placeholder="form.reply_kind === 'markdown' ? '支持 Markdown 语法，可用下方提示的写法' : '机器将要发送出去的内容'"
          />
        </a-form-item>

        <!-- Markdown 语法提示 -->
        <a-form-item v-if="form.reply_kind === 'markdown'" label="Markdown 提示">
          <div class="md-hint">
            <div><code># 标题</code> 一级标题（最多支持 3 级）</div>
            <div><code>**加粗**</code> <code>*斜体*</code> <code>~~删除线~~</code> <code>__下划线__</code></div>
            <div><code>- 列表项</code> 无序列表；<code>1. 列表项</code> 有序列表，可嵌套</div>
            <div><code>![说明 #800px #400px](https://图片地址)</code> 图片，宽高可省略</div>
            <div><code>***</code> 分割线；<code>&gt; 引用</code> 块引用；<code>[文字](https://链接)</code> 超链接</div>
            <div class="md-hint-note">
              单聊/群聊自定义 Markdown 已无需模板权限；频道仍需内邀。图片建议先用平台素材接口上传，避免外链失效。
            </div>
          </div>
        </a-form-item>

        <!-- 附加参数：markdown 按钮 / ark 模板 / 卡片 -->
        <a-form-item v-if="showExtra" label="附加参数">
          <template #label>
            <span>附加参数</span>
            <a-button type="link" size="small" @click="fillExample">填入示例</a-button>
          </template>
          <a-textarea
            v-model:value="form.extra_json"
            :rows="7"
            class="mono-input"
            :status="extraJsonError ? 'error' : ''"
            :placeholder="extraJsonPlaceholder"
          />
          <div v-if="extraJsonError" class="field-error">{{ extraJsonError }}</div>
          <div v-else class="field-hint">
            <template v-if="form.reply_kind === 'card'">
              图文卡片结构：{"card":{"type":"tuwen","content":{"title","description","url","pic_url"}}}
            </template>
            <template v-else-if="form.reply_kind === 'markdown'">
              按钮放在 keyboard：{"keyboard":{"content":{"rows":[{"buttons":[...]}]}}}，按钮点击会收到 INTERACTION_CREATE(type=11)
            </template>
            <template v-else>
              ARK 参数以开放平台申请的模板为准（模板 ID + kv 键值对）。
            </template>
          </div>
        </a-form-item>

        <a-form-item label="优先级" name="priority">
          <a-input-number v-model:value="form.priority" :min="-9999" :max="9999" style="width: 160px" />
          <span class="field-hint inline">数值越大越优先</span>
        </a-form-item>

        <a-form-item label="生效场景">
          <a-checkbox-group v-model:value="form.scenes" :options="sceneOptions" />
          <div class="field-hint">一个都不勾 = 全部场景生效</div>
        </a-form-item>

        <a-form-item label="启用" name="enabled">
          <a-switch v-model:checked="form.enabled" />
        </a-form-item>

        <a-form-item label="备注">
          <a-input v-model:value="form.note" :maxlength="200" placeholder="给自己看的说明，可留空" allow-clear />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { message } from 'ant-design-vue'
import { useRouter } from 'vue-router'
import { PlusOutlined, ReloadOutlined, ThunderboltOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { keywordsApi } from '@/api/keywords'

// 记住上次选择的机器人，两个页面共用同一个 key
const BOT_STORAGE_KEY = 'ypt_selected_bot_id'

const router = useRouter()

const bots = ref([])
const botsLoading = ref(false)
const botId = ref(undefined)

const rows = ref([])
const loading = ref(false)

// 规则测试面板状态（放前面：切换机器人时 onBotChange 要清空结果）
const testText = ref('在吗，价格多少？')
const testScene = ref('group')
const testing = ref(false)
const testResult = ref(null)

const traceLines = computed(() => {
  const trace = testResult.value?.trace
  return Array.isArray(trace) ? trace : []
})

// 命中来源：被敏感词拦下 / 命中快捷回复 / 都没命中，三种要能一眼分开
const hitSource = computed(() => {
  const result = testResult.value
  if (!result) return { text: '-', color: 'default' }
  if (result.blocked) return { text: '被敏感词过滤拦下（action=block）', color: 'red' }
  if (result.matched) return { text: '快捷回复规则命中', color: 'blue' }
  return { text: '未命中任何规则', color: 'default' }
})

// 过滤后文本与原始输入是否不同（命中 action=replace 时会被改写）
const textChanged = computed(() => {
  const before = (testText.value || '').trim()
  const after = String(testResult.value?.filtered_text ?? '')
  return after !== before
})

const matchTypeOptions = [
  { value: 'exact', label: '精确' },
  { value: 'fuzzy', label: '包含' },
  { value: 'prefix', label: '前缀' },
  { value: 'suffix', label: '后缀' },
  { value: 'regex', label: '正则' },
  { value: 'at_only', label: '只@就回' },
]

const replyKindOptions = [
  { value: 'text', label: '纯文本' },
  { value: 'markdown', label: 'Markdown' },
  { value: 'ark', label: 'ARK 模板' },
  { value: 'card', label: '图文卡片' },
]

const sceneOptions = [
  { value: 'group', label: '群聊' },
  { value: 'c2c', label: '单聊' },
  { value: 'channel', label: '频道' },
]

// 需要「附加参数」的回复类型
const EXTRA_KINDS = ['markdown', 'ark', 'card']

const columns = [
  { title: '关键词', key: 'keyword', width: 200 },
  { title: '匹配方式', key: 'match_type', width: 100 },
  { title: '回复类型', key: 'reply_kind', width: 110 },
  { title: '回复预览', key: 'reply', width: 240 },
  { title: '优先级', dataIndex: 'priority', key: 'priority', width: 80 },
  { title: '场景', key: 'scenes', width: 150 },
  { title: '触发次数', dataIndex: 'trigger_count', key: 'trigger_count', width: 90 },
  { title: '启停', key: 'enabled', width: 90 },
  { title: '操作', key: 'action', width: 130, fixed: 'right' },
]

const botOptions = computed(() =>
  bots.value.map((bot) => ({
    value: bot.id,
    label: `${bot.name || bot.remark || bot.appid || `机器人 #${bot.id}`}${
      bot.appid ? `（${bot.appid}）` : ''
    }`,
  }))
)

const goAddBot = () => router.push('/bots/add')

const parseScenes = (raw) => {
  if (!raw) return []
  return String(raw)
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
}

const matchTypeLabel = (value) =>
  matchTypeOptions.find((item) => item.value === value)?.label || value || '-'
const replyKindLabel = (value) =>
  replyKindOptions.find((item) => item.value === value)?.label || value || '-'
const sceneLabel = (value) => sceneOptions.find((item) => item.value === value)?.label || value

const matchTypeColor = (value) => {
  const map = {
    exact: 'blue',
    fuzzy: 'cyan',
    prefix: 'geekblue',
    suffix: 'purple',
    regex: 'magenta',
    at_only: 'orange',
  }
  return map[value] || 'default'
}

const fetchBots = async () => {
  botsLoading.value = true
  try {
    const res = await botsApi.list()
    const data = res?.data
    bots.value = Array.isArray(data) ? data : data?.bots || []

    if (!bots.value.length) {
      botId.value = undefined
      rows.value = []
      return
    }

    const stored = Number(window.localStorage.getItem(BOT_STORAGE_KEY))
    const storedExists = bots.value.some((bot) => bot.id === stored)
    const currentExists = bots.value.some((bot) => bot.id === botId.value)
    if (!currentExists) {
      botId.value = storedExists ? stored : bots.value[0].id
    }
    await fetchRows()
  } catch (error) {
    bots.value = []
    rows.value = []
    if (!error?.response) message.error('机器人列表加载失败，请检查网络')
  } finally {
    botsLoading.value = false
  }
}

const fetchRows = async () => {
  if (!botId.value) {
    rows.value = []
    return
  }
  loading.value = true
  try {
    const res = await keywordsApi.list(botId.value)
    rows.value = Array.isArray(res?.data) ? res.data : res?.data?.items || []
  } catch (error) {
    rows.value = []
    if (!error?.response) message.error('规则列表加载失败，请检查网络')
  } finally {
    loading.value = false
  }
}

// 手动切换机器人：记住选择 + 重新拉规则 + 清空上一次的测试结果
const onBotChange = (value) => {
  if (value) window.localStorage.setItem(BOT_STORAGE_KEY, String(value))
  testResult.value = null
  fetchRows()
}

onMounted(fetchBots)

// ---------------------------------------------------------------- 表单
const modalOpen = ref(false)
const editingId = ref(null)
const saving = ref(false)
const formRef = ref()

const form = reactive({
  keyword: '',
  match_type: 'exact',
  reply_kind: 'text',
  reply: '',
  extra_json: '',
  priority: 0,
  enabled: true,
  scenes: [],
  note: '',
})

const formRules = {
  keyword: [{ required: true, message: '请输入关键词或正则', trigger: 'blur' }],
  match_type: [{ required: true, message: '请选择匹配方式' }],
  reply_kind: [{ required: true, message: '请选择回复类型' }],
  reply: [{ required: true, message: '请输入回复内容', trigger: 'blur' }],
}

const showExtra = computed(() => EXTRA_KINDS.includes(form.reply_kind))

const regexError = computed(() => {
  if (form.match_type !== 'regex') return ''
  const pattern = (form.keyword || '').trim()
  if (!pattern) return ''
  try {
    // eslint-disable-next-line no-new
    new RegExp(pattern)
    return ''
  } catch (error) {
    return `正则无效：${error.message}`
  }
})

const extraJsonError = computed(() => {
  if (!showExtra.value) return ''
  const raw = (form.extra_json || '').trim()
  if (!raw) {
    return form.reply_kind === 'card' ? '图文卡片需要给出 {"card": {...}} 形式的附加参数' : ''
  }
  let parsed
  try {
    parsed = JSON.parse(raw)
  } catch (error) {
    return `JSON 格式错误：${error.message}`
  }
  if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return '附加参数必须是一个 JSON 对象'
  }
  if (form.reply_kind === 'card' && !parsed.card) {
    return 'card 回复需要在附加参数里给出 card 字段'
  }
  return ''
})

const extraJsonPlaceholder = computed(() => {
  if (form.reply_kind === 'card') {
    return '{\n  "card": {\n    "type": "tuwen",\n    "content": {\n      "title": "标题",\n      "description": "描述",\n      "url": "https://...",\n      "pic_url": "https://..."\n    }\n  }\n}'
  }
  if (form.reply_kind === 'ark') {
    return '{\n  "ark": {\n    "template_id": 23,\n    "kv": [\n      { "key": "#TITLE#", "value": "标题" }\n    ]\n  }\n}'
  }
  return '{\n  "keyboard": {\n    "content": {\n      "rows": [\n        {\n          "buttons": [\n            {\n              "id": "btn-1",\n              "render_data": { "label": "确认", "visited_label": "确认", "style": 1 },\n              "action": { "type": 1, "permission": { "type": 2 }, "data": "confirm" }\n            }\n          ]\n        }\n      ]\n    }\n  }\n}'
})

const fillExample = () => {
  const samples = {
    card: {
      card: {
        type: 'tuwen',
        content: {
          title: '标题',
          description: '描述',
          url: 'https://example.com',
          pic_url: 'https://example.com/pic.png',
        },
      },
    },
    ark: {
      ark: {
        template_id: 23,
        kv: [{ key: '#TITLE#', value: '标题' }],
      },
    },
    markdown: {
      keyboard: {
        content: {
          rows: [
            {
              buttons: [
                {
                  id: 'btn-1',
                  render_data: { label: '确认', visited_label: '确认', style: 1 },
                  action: { type: 1, permission: { type: 2 }, data: 'confirm' },
                },
              ],
            },
          ],
        },
      },
    },
  }
  form.extra_json = JSON.stringify(samples[form.reply_kind] || {}, null, 2)
}

const prettifyExtra = (raw) => {
  if (!raw) return ''
  const text = String(raw).trim()
  if (!text || text === '{}') return ''
  try {
    return JSON.stringify(JSON.parse(text), null, 2)
  } catch (error) {
    return text
  }
}

const openCreate = () => {
  editingId.value = null
  Object.assign(form, {
    keyword: '',
    match_type: 'exact',
    reply_kind: 'text',
    reply: '',
    extra_json: '',
    priority: 0,
    enabled: true,
    scenes: [],
    note: '',
  })
  modalOpen.value = true
}

const openEdit = (record) => {
  editingId.value = record.id
  Object.assign(form, {
    keyword: record.keyword || '',
    match_type: record.match_type || 'exact',
    reply_kind: record.reply_kind || 'text',
    reply: record.reply || '',
    extra_json: prettifyExtra(record.extra_json),
    priority: Number(record.priority) || 0,
    enabled: record.enabled !== false,
    scenes: parseScenes(record.scenes),
    note: record.note || '',
  })
  modalOpen.value = true
}

const submitForm = async () => {
  if (!botId.value) {
    message.warning('请先选择机器人')
    return
  }
  try {
    await formRef.value?.validate()
  } catch (error) {
    return
  }
  if (regexError.value) {
    message.error(regexError.value)
    return
  }
  if (extraJsonError.value) {
    message.error(extraJsonError.value)
    return
  }

  const payload = {
    keyword: (form.keyword || '').trim(),
    match_type: form.match_type,
    reply_kind: form.reply_kind,
    reply: form.reply,
    extra_json: showExtra.value ? (form.extra_json || '').trim() || '{}' : '{}',
    priority: Number(form.priority) || 0,
    enabled: form.enabled,
    scenes: form.scenes.length ? form.scenes.join(',') : null,
    note: (form.note || '').trim() || null,
  }

  saving.value = true
  try {
    if (editingId.value) {
      await keywordsApi.update(editingId.value, payload)
      message.success('规则已更新')
    } else {
      await keywordsApi.create({ bot_id: botId.value, ...payload })
      message.success('规则已创建')
    }
    modalOpen.value = false
    await fetchRows()
  } catch (error) {
    // 具体错误由 axios 拦截器提示，这里只兜底网络类失败
    if (!error?.response) message.error('保存失败，请检查网络')
  } finally {
    saving.value = false
  }
}

const toggleEnabled = async (record) => {
  const next = record.enabled
  try {
    await keywordsApi.update(record.id, { enabled: next })
    message.success(next ? '已启用' : '已停用')
  } catch (error) {
    record.enabled = !next
    if (!error?.response) message.error('状态更新失败，请检查网络')
  }
}

const handleDelete = async (record) => {
  try {
    await keywordsApi.remove(record.id)
    message.success('已删除')
    await fetchRows()
  } catch (error) {
    if (!error?.response) message.error('删除失败，请检查网络')
  }
}

// ---------------------------------------------------------------- 规则测试
const runTest = async () => {
  if (!botId.value) {
    message.warning('请先选择机器人')
    return
  }
  if (!(testText.value || '').trim()) {
    message.warning('请输入要测试的内容')
    return
  }
  testing.value = true
  try {
    const res = await keywordsApi.test(botId.value, testText.value, testScene.value)
    testResult.value = res?.data || null
  } catch (error) {
    testResult.value = null
    if (!error?.response) message.error('测试失败，请检查网络')
  } finally {
    testing.value = false
  }
}
</script>

<style scoped>
.head-tip {
  margin-bottom: 16px;
}

.count {
  margin-left: 8px;
  font-weight: 400;
  font-size: 12px;
  color: var(--apple-text-tertiary);
}

.cell-keyword {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.kw {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  word-break: break-all;
}

.kw-note {
  font-size: 12px;
  color: var(--apple-text-tertiary);
}

.reply-preview {
  display: block;
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--apple-text-secondary);
}

.table-empty {
  margin-top: 24px;
}

.panel-hint {
  font-size: 12px;
  color: var(--apple-text-tertiary);
}

.test-result {
  max-height: 560px;
  overflow-y: auto;
}

.hit-source {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.hit-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--apple-text-secondary);
}

.inline-tag {
  margin-left: 6px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  word-break: break-all;
}

.reply-block {
  margin: 0;
  padding: 8px;
  background: var(--apple-bg);
  border-radius: 4px;
  white-space: pre-wrap;
  word-break: break-all;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  max-height: 160px;
  overflow: auto;
}

.trace-title {
  margin: 14px 0 8px;
  font-weight: 600;
  color: var(--apple-text-secondary);
}

.trace-list {
  margin: 0;
  padding-left: 20px;
  font-size: 12px;
  line-height: 1.9;
  color: rgba(0, 0, 0, 0.7);
}

.trace-list li {
  word-break: break-all;
}

.md-hint {
  background: var(--apple-bg);
  border-radius: 6px;
  padding: 10px 12px;
  font-size: 12px;
  line-height: 2;
  color: rgba(0, 0, 0, 0.7);
}

.md-hint code {
  background: var(--apple-border);
  border-radius: 3px;
  padding: 1px 5px;
  margin-right: 4px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.md-hint-note {
  margin-top: 6px;
  color: var(--apple-text-tertiary);
}

.mono-input :deep(textarea) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}

.field-error {
  margin-top: 4px;
  font-size: 12px;
  color: #ff4d4f;
}

.field-ok {
  margin-top: 4px;
  font-size: 12px;
  color: #52c41a;
}

.field-hint {
  margin-top: 4px;
  font-size: 12px;
  color: var(--apple-text-tertiary);
}

.field-hint.inline {
  margin-left: 8px;
  margin-top: 0;
}
</style>
