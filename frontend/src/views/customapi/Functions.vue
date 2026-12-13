<template>
  <div>
    <PageHeader
      title="在线函数"
      subtitle="在平台上直接写 handle(ctx)，平台在隔离子进程里执行；返回字符串就是文本回复，返回 None 表示这条不处理"
    >
      <template #extra>
        <a-select
          v-model:value="botId"
          style="width: 240px"
          placeholder="选择机器人"
          :options="botOptions"
          @change="onBotChange"
        />
        <a-button type="primary" :disabled="!botId" @click="openEditor()">
          <PlusOutlined /> 新建函数
        </a-button>
        <a-button :disabled="!botId" @click="loadList" :loading="loading">刷新</a-button>
      </template>
    </PageHeader>

    <a-empty v-if="!botId" description="先选一个机器人" />
    <a-table
      v-else
      :columns="columns"
      :data-source="list"
      :loading="loading"
      row-key="id"
      size="middle"
      :pagination="false"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'name'">
          <div class="fn-name">{{ record.name }}</div>
          <div class="muted">{{ record.description || '无描述' }}</div>
        </template>
        <template v-else-if="column.key === 'triggers'">
          <a-tag v-if="record.triggers?.all_messages" color="orange">所有消息</a-tag>
          <a-tag v-for="c in record.triggers?.commands || []" :key="c" color="blue">{{ c }}</a-tag>
          <a-tag v-for="k in record.triggers?.keywords || []" :key="k">{{ k }}</a-tag>
          <span v-if="isEmptyTriggers(record)" class="muted">未配置（不会触发）</span>
        </template>
        <template v-else-if="column.key === 'run'">
          {{ record.run_count }} 次
          <div v-if="record.last_error" class="bad" :title="record.last_error">
            {{ record.last_error.slice(0, 24) }}…
          </div>
        </template>
        <template v-else-if="column.key === 'enabled'">
          <a-switch :checked="record.enabled" size="small" @change="(v) => toggle(record, v)" />
        </template>
        <template v-else-if="column.key === 'action'">
          <a-space>
            <a @click="openEditor(record)">编辑</a>
            <a @click="openRunner(record)">运行</a>
            <a-popconfirm title="确认删除？" @confirm="remove(record)">
              <a class="danger">删除</a>
            </a-popconfirm>
          </a-space>
        </template>
      </template>
    </a-table>

    <!-- 编辑器 -->
    <a-drawer
      v-model:open="editorOpen"
      :title="editing.id ? '编辑函数' : '新建函数'"
      width="720"
      :body-style="{ paddingBottom: '80px' }"
    >
      <a-form layout="vertical">
        <a-form-item label="名称" required>
          <a-input v-model:value="editing.name" placeholder="例如：天气查询" />
        </a-form-item>
        <a-form-item label="描述">
          <a-input v-model:value="editing.description" placeholder="这个函数做什么" />
        </a-form-item>

        <a-form-item label="触发条件">
          <a-space direction="vertical" style="width: 100%">
            <a-checkbox v-model:checked="editing.triggers.all_messages">
              所有消息都执行（谨慎开启）
            </a-checkbox>
            <div>
              <div class="muted">命令前缀（用户以这些开头时触发）</div>
              <a-select
                v-model:value="editing.triggers.commands"
                mode="tags"
                style="width: 100%"
                placeholder="输入后回车，如 /天气"
              />
            </div>
            <div>
              <div class="muted">包含关键词（消息里有任一个就触发）</div>
              <a-select
                v-model:value="editing.triggers.keywords"
                mode="tags"
                style="width: 100%"
                placeholder="输入后回车，如 天气"
              />
            </div>
          </a-space>
        </a-form-item>

        <a-form-item label="代码">
          <div class="editor-bar">
            <span class="muted">必须定义 handle(ctx)</span>
            <a @click="insertTemplate">插入模板</a>
          </div>
          <a-textarea
            v-model:value="editing.code"
            :rows="18"
            class="code-editor"
            spellcheck="false"
            placeholder="def handle(ctx): ..."
          />
        </a-form-item>

        <a-form-item label="私有配置（JSON，函数里通过 ctx['config'] 读取）">
          <a-textarea v-model:value="editing.configText" :rows="4" class="code-editor" />
        </a-form-item>

        <a-row :gutter="12">
          <a-col :span="8">
            <a-form-item label="优先级（大的先跑）">
              <a-input-number v-model:value="editing.priority" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="超时（毫秒）">
              <a-input-number
                v-model:value="editing.timeout_ms"
                :min="200"
                :max="30000"
                :step="500"
                style="width: 100%"
              />
            </a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="启用">
              <a-switch v-model:checked="editing.enabled" />
            </a-form-item>
          </a-col>
        </a-row>
      </a-form>

      <template #footer>
        <a-space>
          <a-button @click="editorOpen = false">取消</a-button>
          <a-button type="primary" :loading="saving" @click="save">保存</a-button>
        </a-space>
      </template>
    </a-drawer>

    <!-- 运行测试 -->
    <a-modal
      v-model:open="runnerOpen"
      title="运行测试"
      width="640"
      :footer="null"
    >
      <a-form layout="vertical">
        <a-form-item label="模拟用户输入">
          <a-input v-model:value="runInput" placeholder="例如：/天气 北京" />
        </a-form-item>
        <a-form-item label="场景">
          <a-radio-group v-model:value="runScene">
            <a-radio value="group">群聊</a-radio>
            <a-radio value="c2c">单聊</a-radio>
            <a-radio value="channel">频道</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-button type="primary" :loading="running" @click="runIt">执行</a-button>
      </a-form>

      <a-card v-if="runResult" size="small" style="margin-top: 16px" title="结果">
        <a-alert
          :type="runResult.ok ? 'success' : 'error'"
          :message="runResult.ok ? '执行成功' : '执行失败'"
          :description="`耗时 ${runResult.duration_ms} ms`"
          show-icon
          style="margin-bottom: 12px"
        />
        <pre class="code">{{ runResult.ok ? pretty(runResult.reply) : runResult.error }}</pre>
      </a-card>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import { PlusOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { functionsApi } from '@/api/functions'

const bots = ref([])
const botId = ref(null)
const list = ref([])
const loading = ref(false)
const saving = ref(false)
const running = ref(false)

const editorOpen = ref(false)
const runnerOpen = ref(false)
const runInput = ref('')
const runScene = ref('group')
const runResult = ref(null)
const current = ref(null)

const emptyEditing = () => ({
  id: null,
  name: '',
  description: '',
  code: '',
  configText: '{}',
  triggers: { all_messages: false, commands: [], keywords: [] },
  priority: 0,
  timeout_ms: 5000,
  enabled: true,
})
const editing = ref(emptyEditing())

const botOptions = computed(() =>
  bots.value.map((b) => ({ label: `${b.name || b.appid}（${b.appid}）`, value: b.id })),
)

const columns = [
  { title: '函数', key: 'name', width: 240 },
  { title: '触发条件', key: 'triggers', width: 260 },
  { title: '运行', key: 'run', width: 150 },
  { title: '启用', key: 'enabled', width: 80 },
  { title: '操作', key: 'action', width: 170 },
]

const isEmptyTriggers = (record) => {
  const t = record.triggers || {}
  return !t.all_messages && !(t.commands || []).length && !(t.keywords || []).length
}

const pretty = (v) => JSON.stringify(v, null, 2)

const loadBots = async () => {
  try {
    const res = await botsApi.list({ limit: 100 })
    bots.value = res.data?.bots || []
    const saved = Number(localStorage.getItem('ypt.currentBotId') || 0)
    const hit = bots.value.find((b) => b.id === saved)
    botId.value = (hit || bots.value[0])?.id || null
    if (botId.value) await loadList()
  } catch (e) {
    /* ignore */
  }
}

const onBotChange = () => {
  if (botId.value) localStorage.setItem('ypt.currentBotId', String(botId.value))
  loadList()
}

const loadList = async () => {
  if (!botId.value) return
  loading.value = true
  try {
    const res = await functionsApi.list(botId.value)
    list.value = res.data || []
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const openEditor = (record) => {
  if (record) {
    current.value = record
    editing.value = {
      id: record.id,
      name: record.name,
      description: record.description || '',
      code: record.code,
      configText: JSON.stringify(record.config || {}, null, 2),
      triggers: {
        all_messages: !!record.triggers?.all_messages,
        commands: [...(record.triggers?.commands || [])],
        keywords: [...(record.triggers?.keywords || [])],
      },
      priority: record.priority || 0,
      timeout_ms: record.timeout_ms || 5000,
      enabled: record.enabled,
    }
  } else {
    current.value = null
    editing.value = emptyEditing()
    insertTemplate(true)
  }
  editorOpen.value = true
}

const insertTemplate = async (silent = false) => {
  try {
    const tpl = await fetchTemplate()
    if (!tpl) return
    editing.value.code = tpl
    if (!silent) message.success('已插入模板')
  } catch (e) {
    /* ignore */
  }
}

const fetchTemplate = async () => {
  // 模板接口在 functions 页公开，直接取
  const { default: api } = await import('@/api/index')
  const res = await api.get('/v1/functions/template')
  return res.data?.code || ''
}

const save = async () => {
  if (!editing.value.name.trim()) {
    message.warning('请填名称')
    return
  }
  if (!editing.value.code.trim()) {
    message.warning('代码不能为空')
    return
  }
  let config = {}
  try {
    config = JSON.parse(editing.value.configText || '{}')
  } catch (e) {
    message.error('私有配置不是合法 JSON')
    return
  }

  saving.value = true
  try {
    const payload = {
      name: editing.value.name.trim(),
      description: editing.value.description,
      code: editing.value.code,
      triggers: editing.value.triggers,
      config,
      enabled: editing.value.enabled,
      priority: editing.value.priority,
      timeout_ms: editing.value.timeout_ms,
    }
    if (editing.value.id) {
      await functionsApi.update(editing.value.id, payload)
    } else {
      await functionsApi.create({ ...payload, bot_id: botId.value })
    }
    message.success('已保存')
    editorOpen.value = false
    await loadList()
  } catch (e) {
    /* ignore */
  } finally {
    saving.value = false
  }
}

const toggle = async (record, enabled) => {
  try {
    await functionsApi.update(record.id, { enabled })
    await loadList()
  } catch (e) {
    /* ignore */
  }
}

const remove = async (record) => {
  try {
    await functionsApi.remove(record.id)
    message.success('已删除')
    await loadList()
  } catch (e) {
    /* ignore */
  }
}

const openRunner = (record) => {
  current.value = record
  runInput.value = ''
  runResult.value = null
  runnerOpen.value = true
}

const runIt = async () => {
  if (!current.value) return
  running.value = true
  runResult.value = null
  try {
    const res = await functionsApi.run(current.value.id, {
      content: runInput.value,
      scene: runScene.value,
    })
    runResult.value = res.data
  } catch (e) {
    /* ignore */
  } finally {
    running.value = false
  }
}

onMounted(loadBots)
</script>

<style scoped>
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.fn-name {
  font-weight: 500;
}
.bad {
  color: #ff4d4f;
  font-size: 12px;
}
.danger {
  color: #ff4d4f;
}
.editor-bar {
  display: flex;
  justify-content: space-between;
  margin-bottom: 6px;
}
.code-editor :deep(textarea) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
  line-height: 1.6;
}
.code {
  background: var(--apple-bg);
  padding: 12px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  max-height: 320px;
  overflow: auto;
}
</style>
