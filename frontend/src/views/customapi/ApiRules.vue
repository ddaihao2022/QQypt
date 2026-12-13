<template>
  <div>
    <PageHeader
      title="API 规则"
      subtitle="配一条规则：指令触发 → 请求你的接口 → 按模板回复。命中后平台代你发消息，不需要自己写回调服务"
    >
      <template #extra>
        <a-select
          v-model:value="botId"
          style="width: 240px"
          placeholder="选择机器人"
          :options="botOptions"
          @change="onBotChange"
        />
        <a-button type="primary" :disabled="!botId" @click="openCreate">
          <PlusOutlined /> 新建规则
        </a-button>
        <a-button :disabled="!botId" :loading="loading" @click="loadRules">刷新</a-button>
      </template>
    </PageHeader>

    <a-empty v-if="!botId" description="先在上方选择一个机器人" />

    <template v-else>
      <a-empty v-if="!loading && !rules.length" description="还没有 API 规则">
        <div class="empty-tip">
          一条规则 = 指令触发 → 发 HTTP 请求 → 按模板回复。
          比如「天气 北京」去请求天气接口，再把返回塞进回复模板。
        </div>
        <a-button type="primary" @click="openCreate">
          <PlusOutlined /> 新建第一条规则
        </a-button>
      </a-empty>

      <a-table
        v-else
        :columns="columns"
        :data-source="rules"
        :loading="loading"
        row-key="id"
        size="middle"
        :pagination="false"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'name'">
            <div class="rule-name">{{ record.name }}</div>
            <div v-if="!record.enabled" class="muted">已停用</div>
          </template>

          <template v-else-if="column.key === 'triggers'">
            <a-tag v-for="k in record.triggers?.kinds || []" :key="k" :color="kindColor(k)">
              {{ kindLabel(k) }}
            </a-tag>
            <div v-for="(c, i) in record.triggers?.commands || []" :key="i" class="muted">
              {{ c.keyword }}（{{ matchTypeLabel(c.match_type) }}）
            </div>
            <div v-if="(record.triggers?.event_types || []).length" class="muted">
              事件 {{ (record.triggers.event_types || []).join('、') }}
            </div>
            <div v-if="record.triggers?.cron" class="muted">cron {{ record.triggers.cron }}</div>
          </template>

          <template v-else-if="column.key === 'request'">
            <a-tag :color="record.http_method === 'POST' ? 'blue' : 'default'">
              {{ record.http_method }}
            </a-tag>
            <span class="url" :title="record.url_template">{{ shortUrl(record.url_template) }}</span>
          </template>

          <template v-else-if="column.key === 'scene'">
            {{ sceneLabel(record.scene) }}
          </template>

          <template v-else-if="column.key === 'priority'">
            {{ record.priority }}
          </template>

          <template v-else-if="column.key === 'enabled'">
            <a-switch :checked="record.enabled" size="small" @change="(v) => toggle(record, v)" />
          </template>

          <template v-else-if="column.key === 'run'">
            {{ record.run_count }} 次
            <div v-if="record.last_error" class="bad" :title="record.last_error">
              {{ String(record.last_error).slice(0, 22) }}…
            </div>
          </template>

          <template v-else-if="column.key === 'action'">
            <a-space :size="10">
              <a @click="openEdit(record)">编辑</a>
              <a @click="openTest(record)">试跑</a>
              <a @click="cloneRule(record)">复制</a>
              <a-popconfirm title="确认删除这条规则？" @confirm="removeRule(record)">
                <a class="danger">删除</a>
              </a-popconfirm>
            </a-space>
          </template>
        </template>
      </a-table>

      <div v-if="rules.length" class="foot-note">
        共 {{ total }} 条规则 · 数值越大越优先执行
      </div>
    </template>

    <!-- ------------------------------------------------------- 新建 / 编辑 -->
    <a-drawer
      v-model:open="editorOpen"
      :title="editing.id ? '编辑规则' : '新建规则'"
      width="700"
      :body-style="{ paddingBottom: '24px' }"
    >
      <a-form layout="vertical">
        <!-- 1 规则名称 -->
        <section class="sec">
          <h3 class="sec-title">规则名称</h3>
          <a-form-item required>
            <a-input v-model:value="editing.name" placeholder="例如：天气查询" />
          </a-form-item>
        </section>

        <!-- 2 触发方式 -->
        <section class="sec">
          <h3 class="sec-title">触发方式</h3>
          <div class="sec-hint">可多选；命中任意一种就走后面这条请求</div>
          <a-checkbox-group v-model:value="editing.triggers.kinds">
            <a-checkbox value="command">指令触发</a-checkbox>
            <a-checkbox value="event">事件触发</a-checkbox>
            <a-checkbox value="schedule">定时触发</a-checkbox>
          </a-checkbox-group>
        </section>

        <!-- 3 指令配置 -->
        <section v-if="hasKind('command')" class="sec">
          <h3 class="sec-title">指令配置</h3>

          <a-form-item label="触发关键词">
            <div v-for="(c, i) in editing.triggers.commands" :key="i" class="row-flex">
              <a-input
                v-model:value="c.keyword"
                :placeholder="i === 0 ? '例如：天气' : '例如：查询天气'"
                allow-clear
              />
              <a-select
                v-model:value="c.match_type"
                :options="MATCH_TYPE_OPTIONS"
                style="width: 132px; flex: none"
              />
              <a-button
                v-if="editing.triggers.commands.length > 1"
                type="text"
                class="danger"
                @click="removeCommand(i)"
              >
                <DeleteOutlined />
              </a-button>
            </div>
            <a class="add-link" @click="addCommand">
              <PlusOutlined /> 额外指令
            </a>
          </a-form-item>

          <a-row :gutter="12">
            <a-col :span="12">
              <a-form-item label="参数分隔符">
                <a-select v-model:value="argSepSelect" :options="ARG_SEP_OPTIONS" />
                <a-input
                  v-if="argSepSelect === '__custom__'"
                  v-model:value="editing.arg_separator"
                  placeholder="自定义，如 + 或 @"
                  style="margin-top: 8px"
                />
                <div class="sec-hint">「天气#北京」里的 # 就是它</div>
              </a-form-item>
            </a-col>
            <a-col :span="12">
              <a-form-item label="多结果分割符">
                <a-select v-model:value="resultSepSelect" :options="RESULT_SEP_OPTIONS" />
                <a-input
                  v-if="resultSepSelect === '__custom__'"
                  v-model:value="editing.result_separator"
                  placeholder="自定义分割符"
                  style="margin-top: 8px"
                />
                <div class="sec-hint">接口返回多条时用它拆开，支持【换行】占位符</div>
              </a-form-item>
            </a-col>
          </a-row>
        </section>

        <!-- 3b 事件配置 -->
        <section v-if="hasKind('event')" class="sec">
          <h3 class="sec-title">事件配置</h3>
          <a-form-item label="订阅的事件类型">
            <a-select
              v-model:value="editing.triggers.event_types"
              mode="tags"
              placeholder="选择或直接输入，如 GROUP_ADD_ROBOT"
              :options="eventOptions"
              :max-tag-count="4"
              show-search
              option-filter-prop="label"
            />
            <div class="sec-hint">大写下划线的事件名；留空表示不限定具体事件</div>
          </a-form-item>
        </section>

        <!-- 3c 定时配置 -->
        <section v-if="hasKind('schedule')" class="sec">
          <h3 class="sec-title">定时配置</h3>
          <a-form-item label="cron（5 段：分 时 日 月 周）">
            <a-input v-model:value="editing.triggers.cron" placeholder="例如：0 9 * * *（每天 9:00）" />
            <div class="sec-hint">到点后不带用户输入，规则里的 {用户输入} 会变成空字符串</div>
          </a-form-item>
        </section>

        <!-- 4 请求配置 -->
        <section class="sec">
          <h3 class="sec-title">请求配置</h3>

          <a-row :gutter="12">
            <a-col :span="8">
              <a-form-item label="请求方法">
                <a-radio-group v-model:value="editing.http_method" button-style="solid">
                  <a-radio-button value="GET">GET</a-radio-button>
                  <a-radio-button value="POST">POST</a-radio-button>
                </a-radio-group>
              </a-form-item>
            </a-col>
            <a-col :span="8">
              <a-form-item label="超时（秒）">
                <a-input-number
                  v-model:value="editing.timeout_seconds"
                  :min="1"
                  :max="60"
                  style="width: 100%"
                />
              </a-form-item>
            </a-col>
            <a-col :span="8">
              <a-form-item label="Unicode 解码">
                <a-switch v-model:checked="editing.unicode_decode" />
                <div class="sec-hint">把响应里的 \u4f60 还原成中文</div>
              </a-form-item>
            </a-col>
          </a-row>

          <a-form-item label="请求 URL" required>
            <a-textarea
              ref="urlRef"
              v-model:value="editing.url_template"
              :rows="3"
              class="mono"
              placeholder="https://api.example.com/weather?city={参数1}"
            />
            <div class="chips">
              <span v-for="t in URL_VARS" :key="t" class="chip" @click="insertToken('url', t)">
                {{ t }}
              </span>
            </div>
            <div class="sec-hint">点变量插入到光标处；{参数1} 是「天气#北京」里第 1 段参数</div>
          </a-form-item>

          <a-form-item v-if="editing.http_method === 'POST'" label="请求体（POST）">
            <a-textarea
              ref="bodyRef"
              v-model:value="editing.body_template"
              :rows="4"
              class="mono"
              placeholder='{"text":"{用户输入}","user":"{用户ID}"}'
            />
            <div class="chips">
              <span v-for="t in URL_VARS" :key="t" class="chip" @click="insertToken('body', t)">
                {{ t }}
              </span>
            </div>
          </a-form-item>

          <a-form-item label="请求头（JSON 对象）">
            <div class="row-flex between">
              <span class="sec-hint nomargin">默认 {}，需要鉴权时加 Authorization 之类的头</span>
              <a @click="formatHeaders">格式化</a>
            </div>
            <a-textarea
              v-model:value="editing.headers_json"
              :rows="4"
              class="mono"
              placeholder='{"Content-Type":"application/json"}'
            />
            <div v-if="headersError" class="bad">{{ headersError }}</div>
          </a-form-item>
        </section>

        <!-- 5 回复配置 -->
        <section class="sec">
          <h3 class="sec-title">回复配置</h3>

          <a-form-item label="发送类型">
            <a-radio-group v-model:value="editing.reply_kind" button-style="solid">
              <a-radio-button value="text">文本</a-radio-button>
              <a-radio-button value="markdown">Markdown</a-radio-button>
              <a-radio-button value="card">卡片</a-radio-button>
            </a-radio-group>
          </a-form-item>

          <a-form-item label="回复内容">
            <a-textarea
              ref="replyRef"
              v-model:value="editing.reply_template"
              :rows="5"
              class="mono"
              placeholder="北京今天 {json#data.temp}℃，{json#data.weather}"
            />
            <div class="chips">
              <span v-for="t in REPLY_VARS" :key="t" class="chip" @click="insertToken('reply', t)">
                {{ t }}
              </span>
            </div>
            <div class="sec-hint">
              {json#data.xxx} 按路径取接口返回值；{全部文本} 是原始响应；【序号】取列表第 N 项（写成【1】）
            </div>
          </a-form-item>

          <a-form-item>
            <a-checkbox v-model:checked="editing.quote_reply">引用用户原消息</a-checkbox>
          </a-form-item>
        </section>

        <!-- 6 前后消息 -->
        <section class="sec">
          <h3 class="sec-title">前后消息（可选）</h3>

          <a-form-item>
            <a-checkbox v-model:checked="editing.before_enabled">处理前先发一条</a-checkbox>
            <a-textarea
              v-if="editing.before_enabled"
              v-model:value="editing.before_template"
              :rows="2"
              class="mono"
              placeholder="比如：正在查询，请稍等…"
              style="margin-top: 8px"
            />
          </a-form-item>

          <a-form-item>
            <a-checkbox v-model:checked="editing.after_enabled">处理后补发一条</a-checkbox>
            <a-textarea
              v-if="editing.after_enabled"
              v-model:value="editing.after_template"
              :rows="2"
              class="mono"
              placeholder="比如：数据来自 xx 接口"
              style="margin-top: 8px"
            />
          </a-form-item>
        </section>

        <!-- 7 撤回 -->
        <section class="sec">
          <h3 class="sec-title">主回复撤回</h3>
          <a-form-item label="多少秒后撤回（0 = 不撤回，最大 120）">
            <a-input-number
              v-model:value="editing.recall_seconds"
              :min="0"
              :max="120"
              style="width: 200px"
            />
          </a-form-item>
        </section>

        <!-- 8 错误判断 -->
        <section class="sec">
          <h3 class="sec-title">错误判断（可选）</h3>
          <a-form-item>
            <a-checkbox v-model:checked="editing.error_enabled">启用错误判断</a-checkbox>
            <div class="sec-hint">请求失败或返回被判为错误时，改发下面这条</div>
            <a-textarea
              v-if="editing.error_enabled"
              v-model:value="editing.error_reply"
              :rows="2"
              class="mono"
              placeholder="比如：查询失败，稍后再试"
              style="margin-top: 8px"
            />
          </a-form-item>
        </section>

        <!-- 9 其他设置 -->
        <section class="sec last">
          <h3 class="sec-title">其他设置</h3>
          <a-row :gutter="12">
            <a-col :span="12">
              <a-form-item label="适用场景">
                <a-select v-model:value="editing.scene" :options="SCENE_OPTIONS" />
              </a-form-item>
            </a-col>
            <a-col :span="12">
              <a-form-item label="优先级（越大越优先）">
                <a-input-number v-model:value="editing.priority" style="width: 100%" />
              </a-form-item>
            </a-col>
          </a-row>
          <a-space direction="vertical" :size="6">
            <a-checkbox v-model:checked="editing.enabled">启用这条规则</a-checkbox>
            <a-checkbox v-model:checked="editing.owner_only">仅主人可用</a-checkbox>
            <a-checkbox v-model:checked="editing.c2c_owner_only">私聊仅主人可用</a-checkbox>
          </a-space>
        </section>
      </a-form>

      <template #footer>
        <div class="row-flex between">
          <div>
            <a-tooltip :title="editing.id ? '' : '先保存规则再试跑'">
              <a-button :disabled="!editing.id" @click="testCurrent">试跑</a-button>
            </a-tooltip>
          </div>
          <a-space>
            <a-button @click="editorOpen = false">取消</a-button>
            <a-button type="primary" :loading="saving" @click="save">保存</a-button>
          </a-space>
        </div>
      </template>
    </a-drawer>

    <!-- ------------------------------------------------------- 请求测试 -->
    <a-drawer v-model:open="testOpen" :title="testTitle" width="620">
      <a-alert
        type="info"
        show-icon
        message="试跑会真的发出 HTTP 请求，但不会往 QQ 发消息"
        style="margin-bottom: 16px"
      />

      <a-form layout="vertical">
        <a-form-item label="测试文本" required>
          <a-input v-model:value="testText" placeholder="例如：天气#北京" />
        </a-form-item>
        <a-form-item label="场景">
          <a-radio-group v-model:value="testScene" button-style="solid">
            <a-radio-button value="group">群聊</a-radio-button>
            <a-radio-button value="c2c">单聊</a-radio-button>
          </a-radio-group>
        </a-form-item>
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="模拟用户 ID（可选）">
              <a-input v-model:value="testUserId" placeholder="留空用默认" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="模拟群 ID（可选）">
              <a-input v-model:value="testGroupId" placeholder="留空用默认" />
            </a-form-item>
          </a-col>
        </a-row>
        <a-button type="primary" :loading="testRunning" :disabled="!testRule?.id" @click="runTest">
          发送请求
        </a-button>
      </a-form>

      <template v-if="testResult">
        <a-card size="small" title="匹配结果" style="margin-top: 16px">
          <a-alert
            :type="testResult.ok ? 'success' : 'error'"
            show-icon
            :message="testResult.matched ? '命中规则' : '未命中规则'"
            :description="testResult.reason || '没给出原因'"
          />
          <div class="kv">
            <span>状态码</span>
            <b>{{ statusText(testResult.status) }}</b>
            <span>耗时</span>
            <b>{{ testResult.elapsed_ms }} ms</b>
          </div>
        </a-card>

        <a-card size="small" title="实际请求" style="margin-top: 12px">
          <div class="kv-line">
            <a-tag>{{ testResult.request?.method }}</a-tag>
            <code class="url-full">{{ testResult.request?.url }}</code>
          </div>
          <div class="muted">请求头</div>
          <pre class="code">{{ prettyJson(testResult.request?.headers) }}</pre>
          <template v-if="testResult.request?.body">
            <div class="muted">请求体</div>
            <pre class="code">{{ testResult.request.body }}</pre>
          </template>
        </a-card>

        <a-card size="small" title="原始响应片段" style="margin-top: 12px">
          <pre class="code">{{ testResult.raw_excerpt || '（空响应）' }}</pre>
        </a-card>

        <a-card size="small" title="将要发送的回复" style="margin-top: 12px">
          <template v-if="(testResult.replies || []).length">
            <div v-for="(r, i) in testResult.replies" :key="i" class="reply-item">
              <span class="reply-no">{{ i + 1 }}</span>
              <pre class="code">{{ r }}</pre>
            </div>
          </template>
          <div v-else class="muted">没有要发送的回复</div>
        </a-card>

        <a-alert
          v-if="testResult.error"
          type="warning"
          show-icon
          :message="testResult.error"
          style="margin-top: 12px"
        />
      </template>
    </a-drawer>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import { DeleteOutlined, PlusOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { eventsApi } from '@/api/events'
import { apiRulesApi } from '@/api/apiRules'

const URL_VARS = [
  '{用户输入}',
  '{数字参数}',
  '{参数1}',
  '{参数2}',
  '{用户ID}',
  '{群ID}',
  '{机器人QQ}',
  '{当前时间}',
]

// 回复模板多这几个：路径取值 / 原始文本 / 列表第 N 项
const REPLY_VARS = [...URL_VARS, '{json#data.xxx}', '{全部文本}', '【1】']

const MATCH_TYPE_OPTIONS = [
  { label: '精准匹配', value: 'exact' },
  { label: '模糊匹配', value: 'fuzzy' },
  { label: '按钮数据', value: 'button' },
]

const SCENE_OPTIONS = [
  { label: '全部场景', value: 'all' },
  { label: '仅群聊', value: 'group' },
  { label: '仅单聊', value: 'c2c' },
]

const ARG_SEP_OPTIONS = [
  { label: '#（井号）', value: '#' },
  { label: '/（斜杠）', value: '/' },
  { label: '空格', value: ' ' },
  { label: '， （中文逗号）', value: '，' },
  { label: '自定义', value: '__custom__' },
]

const RESULT_SEP_OPTIONS = [
  { label: '换行', value: '\n' },
  { label: '分号 ;', value: ';' },
  { label: '竖线 |', value: '|' },
  { label: '逗号 ,', value: ',' },
  { label: '自定义', value: '__custom__' },
]

const KIND_LABELS = { command: '指令', event: '事件', schedule: '定时' }
const MATCH_LABELS = { exact: '精准', fuzzy: '模糊', button: '按钮' }
const SCENE_LABELS = { all: '全部', group: '群聊', c2c: '单聊' }

const bots = ref([])
const botId = ref(null)
const rules = ref([])
const total = ref(0)
const loading = ref(false)
const saving = ref(false)
const eventCatalog = ref([])

const editorOpen = ref(false)
const urlRef = ref(null)
const bodyRef = ref(null)
const replyRef = ref(null)

const testOpen = ref(false)
const testRule = ref(null)
const testText = ref('')
const testScene = ref('group')
const testUserId = ref('')
const testGroupId = ref('')
const testRunning = ref(false)
const testResult = ref(null)

const columns = [
  { title: '规则名称', key: 'name', width: 180 },
  { title: '触发方式', key: 'triggers', width: 240 },
  { title: '请求', key: 'request' },
  { title: '场景', key: 'scene', width: 80 },
  { title: '优先级', key: 'priority', width: 90 },
  { title: '启用', key: 'enabled', width: 80 },
  { title: '运行 / 错误', key: 'run', width: 150 },
  { title: '操作', key: 'action', width: 190 },
]

const emptyEditing = () => ({
  id: null,
  name: '',
  enabled: true,
  priority: 0,
  triggers: {
    kinds: ['command'],
    commands: [{ keyword: '', match_type: 'exact' }],
    event_types: [],
    cron: null,
  },
  arg_separator: '#',
  result_separator: '\n',
  scene: 'all',
  http_method: 'GET',
  url_template: '',
  headers_json: '{}',
  body_template: '',
  timeout_seconds: 10,
  unicode_decode: true,
  reply_kind: 'text',
  reply_template: '',
  quote_reply: false,
  before_enabled: false,
  before_template: '',
  after_enabled: false,
  after_template: '',
  recall_seconds: 0,
  error_enabled: false,
  error_reply: '',
  owner_only: false,
  c2c_owner_only: false,
})

const editing = ref(emptyEditing())

const botOptions = computed(() =>
  bots.value.map((b) => ({ label: `${b.name || b.appid}（${b.appid}）`, value: b.id })),
)

const eventOptions = computed(() =>
  eventCatalog.value.map((e) => ({ label: `${e.name} · ${e.type}`, value: e.type })),
)

const testTitle = computed(() => `请求测试 · ${testRule.value?.name || '未命名规则'}`)

// 分隔符用下拉更好选：先认预设，认不出来就是「自定义」
const argSepSelect = computed({
  get: () => {
    const v = editing.value.arg_separator
    return ARG_SEP_OPTIONS.some((o) => o.value === v) ? v : '__custom__'
  },
  set: (v) => {
    editing.value.arg_separator = v === '__custom__' ? '' : v
  },
})

const resultSepSelect = computed({
  get: () => {
    const v = editing.value.result_separator
    return RESULT_SEP_OPTIONS.some((o) => o.value === v) ? v : '__custom__'
  },
  set: (v) => {
    editing.value.result_separator = v === '__custom__' ? '' : v
  },
})

const headersError = computed(() => {
  const raw = (editing.value.headers_json || '').trim()
  if (!raw) return ''
  let parsed = null
  try {
    parsed = JSON.parse(raw)
  } catch (e) {
    return '不是合法 JSON，检查引号和逗号'
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return '必须是 JSON 对象，例如 {"Content-Type":"application/json"}'
  }
  return ''
})

const hasKind = (kind) => (editing.value.triggers.kinds || []).includes(kind)
const kindLabel = (k) => KIND_LABELS[k] || k
const kindColor = (k) => (k === 'command' ? 'blue' : k === 'event' ? 'purple' : 'orange')
const matchTypeLabel = (v) => MATCH_LABELS[v] || v
const sceneLabel = (v) => SCENE_LABELS[v] || v
const statusText = (v) => (v === null || v === undefined ? '未拿到（请求没发出）' : String(v))

const shortUrl = (url) => {
  const text = String(url || '')
  return text.length > 46 ? `${text.slice(0, 46)}…` : text
}

const prettyJson = (v) => {
  if (v === null || v === undefined || v === '') return '（无）'
  if (typeof v === 'string') return v
  try {
    return JSON.stringify(v, null, 2)
  } catch (e) {
    return String(v)
  }
}

const addCommand = () => {
  editing.value.triggers.commands.push({ keyword: '', match_type: 'exact' })
}

const removeCommand = (index) => {
  if (editing.value.triggers.commands.length <= 1) return
  editing.value.triggers.commands.splice(index, 1)
}

// 变量 chip 要落在光标处，所以得摸到 a-textarea 内部的真 textarea
const insertToken = (target, token) => {
  const map = {
    url: { field: 'url_template', el: urlRef.value },
    body: { field: 'body_template', el: bodyRef.value },
    reply: { field: 'reply_template', el: replyRef.value },
  }
  const hit = map[target]
  if (!hit) return
  const textarea = hit.el?.resizableTextArea?.textArea
  const current = editing.value[hit.field] || ''
  if (!textarea) {
    editing.value[hit.field] = current + token
    return
  }
  const start = typeof textarea.selectionStart === 'number' ? textarea.selectionStart : current.length
  const end = typeof textarea.selectionEnd === 'number' ? textarea.selectionEnd : current.length
  editing.value[hit.field] = current.slice(0, start) + token + current.slice(end)
  nextTick(() => {
    textarea.focus()
    const pos = start + token.length
    textarea.setSelectionRange(pos, pos)
  })
}

const formatHeaders = () => {
  if (headersError.value) {
    message.warning('先修好 JSON 再格式化')
    return
  }
  const raw = (editing.value.headers_json || '').trim() || '{}'
  editing.value.headers_json = JSON.stringify(JSON.parse(raw), null, 2)
}

const loadBots = async () => {
  try {
    const res = await botsApi.list({ limit: 100 })
    bots.value = res.data?.bots || []
    const saved = Number(localStorage.getItem('ypt.currentBotId') || 0)
    const hit = bots.value.find((b) => b.id === saved)
    botId.value = (hit || bots.value[0])?.id || null
    if (botId.value) await loadRules()
  } catch (e) {
    /* 拦截器已经提示过了 */
  }
}

const loadCatalog = async () => {
  try {
    const res = await eventsApi.catalog()
    eventCatalog.value = res.data?.events || []
  } catch (e) {
    /* 事件目录取不到就别管，标签输入照样能用 */
  }
}

const loadRules = async () => {
  if (!botId.value) return
  loading.value = true
  try {
    const res = await apiRulesApi.list(botId.value)
    rules.value = res.data?.items || []
    total.value = res.data?.total ?? rules.value.length
  } catch (e) {
    /* 拦截器已经提示过了 */
  } finally {
    loading.value = false
  }
}

const onBotChange = () => {
  if (botId.value) localStorage.setItem('ypt.currentBotId', String(botId.value))
  rules.value = []
  total.value = 0
  loadRules()
}

const toEditing = (rule) => {
  const base = emptyEditing()
  const t = rule.triggers || {}
  const commands = (t.commands || []).map((c) => ({
    keyword: c.keyword || '',
    match_type: c.match_type || 'exact',
  }))
  return {
    ...base,
    id: rule.id,
    name: rule.name || '',
    enabled: !!rule.enabled,
    priority: rule.priority ?? 0,
    triggers: {
      kinds: [...(t.kinds || [])],
      commands: commands.length ? commands : base.triggers.commands,
      event_types: [...(t.event_types || [])],
      cron: t.cron || null,
    },
    arg_separator: rule.arg_separator ?? '#',
    result_separator: rule.result_separator ?? '\n',
    scene: rule.scene || 'all',
    http_method: rule.http_method || 'GET',
    url_template: rule.url_template || '',
    headers_json: rule.headers_json || '{}',
    body_template: rule.body_template || '',
    timeout_seconds: rule.timeout_seconds ?? 10,
    unicode_decode: rule.unicode_decode !== false,
    reply_kind: rule.reply_kind || 'text',
    reply_template: rule.reply_template || '',
    quote_reply: !!rule.quote_reply,
    before_enabled: !!rule.before_enabled,
    before_template: rule.before_template || '',
    after_enabled: !!rule.after_enabled,
    after_template: rule.after_template || '',
    recall_seconds: rule.recall_seconds ?? 0,
    error_enabled: !!rule.error_enabled,
    error_reply: rule.error_reply || '',
    owner_only: !!rule.owner_only,
    c2c_owner_only: !!rule.c2c_owner_only,
  }
}

const openCreate = () => {
  editing.value = emptyEditing()
  editorOpen.value = true
}

const openEdit = (record) => {
  editing.value = toEditing(record)
  editorOpen.value = true
}

// 校验放一处，保存和提交前都走它，返回一句话就够给用户看
const validate = () => {
  const e = editing.value
  if (!e.name.trim()) return '请填写规则名称'
  if (!(e.triggers.kinds || []).length) return '至少要选一种触发方式'
  if (hasKind('command')) {
    const keywords = e.triggers.commands.filter((c) => (c.keyword || '').trim())
    if (!keywords.length) return '指令触发至少要有一个触发关键词'
  }
  if (hasKind('schedule')) {
    const parts = String(e.triggers.cron || '').trim().split(/\s+/).filter(Boolean)
    if (parts.length !== 5) return 'cron 要 5 段，例如 0 9 * * *'
  }
  const url = (e.url_template || '').trim()
  if (!url) return '请填写请求 URL'
  if (!/^https?:\/\//i.test(url)) return '请求 URL 要以 http:// 或 https:// 开头'
  if (headersError.value) return headersError.value
  const timeout = Number(e.timeout_seconds)
  if (!(timeout >= 1 && timeout <= 60)) return '超时要填 1~60 秒'
  const recall = Number(e.recall_seconds)
  if (!(recall >= 0 && recall <= 120)) return '撤回秒数要在 0~120 之间'
  if (e.before_enabled && !(e.before_template || '').trim()) return '开了处理前消息就要填内容'
  if (e.after_enabled && !(e.after_template || '').trim()) return '开了处理后消息就要填内容'
  return ''
}

const buildPayload = () => {
  const e = editing.value
  const kinds = e.triggers.kinds || []
  const cron = String(e.triggers.cron || '').trim()
  return {
    bot_id: botId.value,
    name: e.name.trim(),
    enabled: e.enabled,
    priority: Number(e.priority) || 0,
    triggers: {
      kinds,
      commands: e.triggers.commands
        .filter((c) => (c.keyword || '').trim())
        .map((c) => ({ keyword: c.keyword.trim(), match_type: c.match_type || 'exact' })),
      event_types: kinds.includes('event') ? e.triggers.event_types || [] : [],
      cron: kinds.includes('schedule') && cron ? cron : null,
    },
    arg_separator: e.arg_separator || '#',
    result_separator: e.result_separator || '\n',
    scene: e.scene,
    http_method: e.http_method,
    url_template: e.url_template.trim(),
    headers_json: (e.headers_json || '{}').trim() || '{}',
    body_template: e.http_method === 'POST' ? e.body_template || null : null,
    timeout_seconds: Number(e.timeout_seconds) || 10,
    unicode_decode: e.unicode_decode,
    reply_kind: e.reply_kind,
    reply_template: e.reply_template || '',
    quote_reply: e.quote_reply,
    before_enabled: e.before_enabled,
    before_template: e.before_enabled ? e.before_template || null : null,
    after_enabled: e.after_enabled,
    after_template: e.after_enabled ? e.after_template || null : null,
    recall_seconds: Number(e.recall_seconds) || 0,
    error_enabled: e.error_enabled,
    error_reply: e.error_enabled ? e.error_reply || null : null,
    owner_only: e.owner_only,
    c2c_owner_only: e.c2c_owner_only,
  }
}

const save = async () => {
  const problem = validate()
  if (problem) {
    message.warning(problem)
    return
  }
  saving.value = true
  try {
    const payload = buildPayload()
    if (editing.value.id) {
      // 更新只带要改的字段，bot_id 是创建时的归属，不重复提交
      delete payload.bot_id
      await apiRulesApi.update(editing.value.id, payload)
    } else {
      await apiRulesApi.create(payload)
    }
    message.success('已保存')
    editorOpen.value = false
    await loadRules()
  } catch (e) {
    /* 拦截器已经提示过了 */
  } finally {
    saving.value = false
  }
}

const toggle = async (record, enabled) => {
  try {
    await apiRulesApi.update(record.id, { enabled })
    await loadRules()
  } catch (e) {
    /* 拦截器已经提示过了 */
  }
}

const cloneRule = async (record) => {
  try {
    await apiRulesApi.clone(record.id)
    message.success('已复制')
    await loadRules()
  } catch (e) {
    /* 拦截器已经提示过了 */
  }
}

const removeRule = async (record) => {
  try {
    await apiRulesApi.remove(record.id)
    message.success('已删除')
    await loadRules()
  } catch (e) {
    /* 拦截器已经提示过了 */
  }
}

const openTest = (record) => {
  testRule.value = record
  testResult.value = null
  testUserId.value = ''
  testGroupId.value = ''
  testScene.value = record.scene === 'c2c' ? 'c2c' : 'group'
  const first = (record.triggers?.commands || [])[0]?.keyword || ''
  testText.value = first ? `${first}${record.arg_separator || '#'}测试` : ''
  testOpen.value = true
}

const testCurrent = () => {
  const saved = rules.value.find((r) => r.id === editing.value.id)
  openTest(
    saved || {
      id: editing.value.id,
      name: editing.value.name,
      scene: editing.value.scene,
      arg_separator: editing.value.arg_separator,
      triggers: editing.value.triggers,
    },
  )
}

const runTest = async () => {
  if (!testRule.value?.id) return
  if (!testText.value.trim()) {
    message.warning('先填一段测试文本')
    return
  }
  testRunning.value = true
  testResult.value = null
  try {
    // send: false —— 只验证链路，不真的发 QQ 消息
    const res = await apiRulesApi.test(testRule.value.id, {
      text: testText.value,
      scene: testScene.value,
      user_id: testUserId.value.trim() || undefined,
      group_id: testGroupId.value.trim() || undefined,
      send: false,
    })
    testResult.value = res.data
  } catch (e) {
    /* 拦截器已经提示过了 */
  } finally {
    testRunning.value = false
  }
}

onMounted(() => {
  loadBots()
  loadCatalog()
})
</script>

<style scoped>
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.bad {
  color: #ff4d4f;
  font-size: 12px;
  margin-top: 4px;
}
.danger {
  color: #ff4d4f;
}
.rule-name {
  font-weight: 500;
  color: var(--apple-text);
}
.url {
  color: var(--apple-text-secondary);
  font-size: 12.5px;
  word-break: break-all;
}
.url-full {
  font-size: 12px;
  word-break: break-all;
  color: var(--apple-text-secondary);
}
.empty-tip {
  max-width: 460px;
  margin: 0 auto 16px;
  color: var(--apple-text-secondary);
  font-size: 13px;
  line-height: 1.7;
}
.foot-note {
  margin-top: 12px;
  color: var(--apple-text-tertiary);
  font-size: 12.5px;
}

/* ---------------- 抽屉里的分节 ---------------- */
.sec {
  padding: 4px 0 14px;
  margin-bottom: 10px;
  border-bottom: 1px solid var(--apple-border);
}
.sec.last {
  border-bottom: none;
  margin-bottom: 0;
}
.sec-title {
  font-size: 13.5px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--apple-text);
  margin: 0 0 10px;
}
.sec-hint {
  margin-top: 6px;
  color: var(--apple-text-tertiary);
  font-size: 12px;
  line-height: 1.6;
}
.sec-hint.nomargin {
  margin-top: 0;
}

.row-flex {
  display: flex;
  align-items: center;
  gap: 8px;
}
.row-flex.between {
  justify-content: space-between;
  margin-bottom: 6px;
}
.row-flex + .row-flex {
  margin-top: 8px;
}
.add-link {
  display: inline-block;
  margin-top: 10px;
  font-size: 12.5px;
}

/* ---------------- 变量 chips ---------------- */
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.chip {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11.5px;
  line-height: 1;
  padding: 5px 8px;
  border-radius: 999px;
  border: 1px solid var(--apple-border);
  background: var(--apple-surface-muted);
  color: var(--apple-text-secondary);
  cursor: pointer;
  transition: all 0.2s var(--apple-ease);
  user-select: none;
}
.chip:hover {
  border-color: var(--apple-blue);
  background: var(--apple-blue-soft);
  color: var(--apple-blue);
}

.mono :deep(textarea) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
  line-height: 1.6;
}

/* ---------------- 测试面板 ---------------- */
.kv {
  display: grid;
  grid-template-columns: auto 1fr auto 1fr;
  gap: 6px 10px;
  margin-top: 12px;
  font-size: 12.5px;
  color: var(--apple-text-tertiary);
}
.kv b {
  color: var(--apple-text);
  font-weight: 600;
}
.kv-line {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 10px;
}
.code {
  background: var(--apple-bg);
  padding: 10px 12px;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.6;
  margin: 4px 0 0;
  max-height: 260px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-all;
}
.reply-item {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}
.reply-item + .reply-item {
  margin-top: 10px;
}
.reply-no {
  flex: none;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--apple-blue-soft);
  color: var(--apple-blue);
  font-size: 11px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
  margin-top: 6px;
}
.reply-item .code {
  flex: 1;
  margin-top: 0;
}
</style>
