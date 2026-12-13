<template>
  <div>
    <PageHeader
      title="定时消息"
      subtitle="让机器人主动推：每隔 N 分钟、每天固定时间、或者按 cron 表达式，到点自动发到群聊或单聊"
    >
      <template #extra>
        <a-select
          v-model:value="botId"
          style="width: 240px"
          placeholder="选择机器人"
          :options="botOptions"
          @change="onBotChange"
        />
        <a-button :disabled="!botId" :loading="loading" @click="load">刷新</a-button>
        <a-button type="primary" :disabled="!botId" @click="openEditor()">
          <PlusOutlined /> 新建定时消息
        </a-button>
      </template>
    </PageHeader>

    <a-empty v-if="!botId" description="先选一个机器人" />

    <template v-else>
      <a-table
        :columns="columns"
        :data-source="rows"
        :loading="loading"
        :pagination="false"
        row-key="id"
        size="middle"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'name'">
            <div class="title">{{ record.name || '未命名定时消息' }}</div>
            <a-tag>{{ kindLabel(record.kind) }}</a-tag>
          </template>

          <template v-else-if="column.key === 'target'">
            <a-tag :color="record.scene === 'group' ? 'blue' : 'purple'">
              {{ sceneLabel(record.scene) }}
            </a-tag>
            <div class="mono muted" :title="record.target">{{ shortId(record.target) }}</div>
          </template>

          <template v-else-if="column.key === 'content'">
            <div class="content">{{ record.content }}</div>
          </template>

          <template v-else-if="column.key === 'schedule'">
            <div>{{ scheduleLabel(record) }}</div>
            <div class="muted">
              已执行 {{ record.run_count }} 次
            </div>
          </template>

          <template v-else-if="column.key === 'next'">
            <template v-if="record.next_run_at">
              <div>{{ formatTime(record.next_run_at) }}</div>
              <div class="muted">{{ fromNow(record.next_run_at) }}</div>
            </template>
            <span v-else class="muted">未排期</span>
          </template>

          <template v-else-if="column.key === 'last'">
            <template v-if="record.last_result">
              <a-badge
                :status="record.last_result === 'success' ? 'success' : 'error'"
                :text="record.last_result === 'success' ? '成功' : '失败'"
              />
              <div v-if="record.last_result !== 'success'" class="muted err">
                {{ record.last_result }}
              </div>
              <div class="muted">{{ record.last_run_at ? formatTime(record.last_run_at) : '' }}</div>
            </template>
            <span v-else class="muted">还没执行过</span>
          </template>

          <template v-else-if="column.key === 'enabled'">
            <a-switch
              :checked="record.enabled"
              size="small"
              @change="(v) => onToggle(record, v)"
            />
          </template>

          <template v-else-if="column.key === 'action'">
            <a-space size="middle">
              <a @click="openEditor(record)">编辑</a>
              <a :class="{ disabled: runningId === record.id }" @click="onRun(record)">
                {{ runningId === record.id ? '发送中…' : '立即执行' }}
              </a>
              <a-popconfirm title="确认删除这条定时消息？" @confirm="onDelete(record)">
                <a class="danger">删除</a>
              </a-popconfirm>
            </a-space>
          </template>
        </template>

        <template #emptyText>
          <div class="empty">
            <div class="empty-title">还没有定时消息</div>
            <div class="muted">
              配一条规则，机器人就会按时主动推送：每天早报、每 30 分钟提醒、按 cron 精确到分钟都行
            </div>
            <a-button type="primary" style="margin-top: 14px" @click="openEditor()">
              <PlusOutlined /> 新建第一条
            </a-button>
          </div>
        </template>
      </a-table>
    </template>

    <!-- 新建 / 编辑抽屉 -->
    <a-drawer
      v-model:open="editorOpen"
      :title="editing.id ? '编辑定时消息' : '新建定时消息'"
      width="640"
    >
      <a-form layout="vertical">
        <a-form-item label="备注名">
          <a-input v-model:value="editing.name" placeholder="例如：早间提醒 / 群签到广播" />
        </a-form-item>

        <a-row :gutter="12">
          <a-col :span="10">
            <a-form-item label="场景">
              <a-radio-group v-model:value="editing.scene">
                <a-radio value="group">群聊</a-radio>
                <a-radio value="c2c">单聊</a-radio>
              </a-radio-group>
            </a-form-item>
          </a-col>
          <a-col :span="14">
            <a-form-item label="目标 openid">
              <a-input
                v-model:value="editing.target"
                :placeholder="
                  editing.scene === 'group' ? 'group_openid，例如 8B0F...' : 'user_openid，例如 6A1C...'
                "
              />
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="消息类型">
          <a-radio-group v-model:value="editing.kind">
            <a-radio value="text">文本</a-radio>
            <a-radio value="markdown">Markdown</a-radio>
            <a-radio value="card">图文卡片</a-radio>
          </a-radio-group>
        </a-form-item>

        <a-form-item label="内容">
          <a-textarea
            v-model:value="editing.content"
            :rows="5"
            :placeholder="
              editing.kind === 'card'
                ? '卡片标题（简短说明）'
                : '今天的任务清单已经更新，记得查看～'
            "
          />
        </a-form-item>

        <a-form-item
          v-if="editing.kind !== 'text'"
          label="附加参数（JSON）"
          :extra="extraHint"
        >
          <a-textarea v-model:value="editing.extra_json" :rows="5" class="code" />
        </a-form-item>

        <a-form-item label="调度方式">
          <a-radio-group v-model:value="editing.schedule_type">
            <a-radio value="interval">每 N 分钟</a-radio>
            <a-radio value="daily">每天 HH:mm</a-radio>
            <a-radio value="cron">cron 表达式</a-radio>
          </a-radio-group>
        </a-form-item>

        <a-form-item v-if="editing.schedule_type === 'interval'" label="间隔（分钟）">
          <a-input-number
            v-model:value="editing.interval_minutes"
            :min="1"
            :max="525600"
            style="width: 200px"
          />
          <span class="muted" style="margin-left: 8px">最小 1 分钟，扫描精度 30 秒</span>
        </a-form-item>

        <a-form-item v-else-if="editing.schedule_type === 'daily'" label="每天几点">
          <a-input
            v-model:value="editing.daily_time"
            placeholder="09:30"
            style="width: 160px"
            maxlength="5"
          />
          <span class="muted" style="margin-left: 8px">24 小时制，HH:MM</span>
        </a-form-item>

        <a-form-item
          v-else
          label="cron 表达式"
          extra="5 段：分 时 日 月 周。支持 * 、数字、a-b、*/n、逗号列表，例如 0 9 * * 1-5（工作日 9:00）"
        >
          <a-input
            v-model:value="editing.cron_expr"
            placeholder="*/30 9-18 * * 1-5"
            class="code-input"
          />
        </a-form-item>

        <a-alert type="info" show-icon :message="nextPreview" style="margin-bottom: 16px" />

        <a-form-item>
          <a-switch v-model:checked="editing.enabled" />
          <span class="muted" style="margin-left: 8px">启用（关闭后不会再自动发送）</span>
        </a-form-item>
      </a-form>

      <template #footer>
        <a-space>
          <a-button @click="editorOpen = false">取消</a-button>
          <a-button type="primary" :loading="saving" @click="save">保存</a-button>
        </a-space>
      </template>
    </a-drawer>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { formatServerTime } from '@/utils/time'
import { message } from 'ant-design-vue'
import { PlusOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { scheduleApi } from '@/api/schedule'

const bots = ref([])
const botId = ref(null)
const rows = ref([])
const loading = ref(false)
const runningId = ref(null)
const saving = ref(false)

const editorOpen = ref(false)
// 打开抽屉时的服务端快照，用来判断 cron 配置有没有改过（改过就等后端重算）
const origin = ref({})

const columns = [
  { title: '名称', key: 'name', width: 170 },
  { title: '目标', key: 'target', width: 170 },
  { title: '内容摘要', key: 'content' },
  { title: '调度', key: 'schedule', width: 170 },
  { title: '下次执行', key: 'next', width: 175 },
  { title: '上次结果', key: 'last', width: 160 },
  { title: '启用', key: 'enabled', width: 70 },
  { title: '操作', key: 'action', width: 190 },
]

const emptyRow = () => ({
  id: null,
  name: '',
  content: '',
  kind: 'text',
  extra_json: '{}',
  scene: 'group',
  target: '',
  schedule_type: 'interval',
  interval_minutes: 30,
  daily_time: '09:30',
  cron_expr: '0 9 * * 1-5',
  enabled: true,
})

const editing = ref(emptyRow())

const botOptions = computed(() =>
  bots.value.map((b) => ({ label: `${b.name || b.appid}（${b.appid}）`, value: b.id })),
)

const sceneLabel = (s) => ({ group: '群聊', c2c: '单聊' }[s] || s)
const kindLabel = (k) => ({ text: '文本', markdown: 'Markdown', card: '卡片' }[k] || k)
const shortId = (v) =>
  v ? String(v).slice(0, 10) + (String(v).length > 10 ? '…' : '') : '-'
const formatTime = (v) => formatServerTime(v)

const scheduleLabel = (row) => {
  if (row.schedule_type === 'interval') return `每 ${row.interval_minutes || '?'} 分钟`
  if (row.schedule_type === 'daily') return `每天 ${row.daily_time || '--:--'}`
  return `cron：${row.cron_expr || ''}`
}

const fromNow = (v) => {
  const diff = new Date(v).getTime() - Date.now()
  if (Number.isNaN(diff)) return ''
  const abs = Math.abs(diff)
  const minute = 60 * 1000
  const hour = 60 * minute
  const day = 24 * hour
  const text =
    abs < minute
      ? `${Math.max(1, Math.round(abs / 1000))} 秒`
      : abs < hour
        ? `${Math.round(abs / minute)} 分钟`
        : abs < day
          ? `${Math.round(abs / hour)} 小时`
          : `${Math.round(abs / day)} 天`
  return diff >= 0 ? `${text}后` : `已过期 ${text}`
}

const extraHint = computed(() =>
  editing.value.kind === 'card'
    ? '需要 {"card":{"type":"tuwen","content":{"title":"","description":"","url":"","pic_url":""}}}'
    : '可选：{"keyboard":{"content":{"rows":[{"buttons":[...]}]}}}',
)

// 一句人话：按当前表单配置，下一次大概什么时候发
const nextPreview = computed(() => {
  const form = editing.value
  if (!form.enabled) return '当前为停用状态，保存后不会自动发送'

  if (form.schedule_type === 'interval') {
    const n = Number(form.interval_minutes || 0)
    if (!n) return '填写间隔分钟数后才会排期'
    return `每 ${n} 分钟发一次，保存后约 ${n} 分钟后第一次执行`
  }

  if (form.schedule_type === 'daily') {
    const text = String(form.daily_time || '').trim()
    if (!/^\d{1,2}:\d{2}$/.test(text)) return '填成 HH:MM（例如 09:30）后才会排期'
    const [hour, minute] = text.split(':').map(Number)
    const now = new Date()
    const target = new Date(now.getFullYear(), now.getMonth(), now.getDate(), hour, minute, 0, 0)
    const isTomorrow = target <= now
    if (isTomorrow) target.setDate(target.getDate() + 1)
    const pad = (n) => String(n).padStart(2, '0')
    return `下一次：${isTomorrow ? '明天' : '今天'} ${pad(hour)}:${pad(minute)}（按本机时间）`
  }

  const expr = String(form.cron_expr || '').trim()
  if (!expr) return '填写 5 段 cron 表达式后才会排期'
  if (expr.split(/\s+/).length !== 5) return 'cron 需要 5 段：分 时 日 月 周'
  const unchanged =
    form.id && origin.value.schedule_type === 'cron' && origin.value.cron_expr === expr
  if (unchanged && origin.value.next_run_at) {
    return `下一次：${formatTime(origin.value.next_run_at)}（${fromNow(origin.value.next_run_at)}）`
  }
  return '保存后由后端按表达式算出下次执行时间'
})

const loadBots = async () => {
  try {
    const res = await botsApi.list({ limit: 100 })
    bots.value = res.data?.bots || []
    const saved = Number(localStorage.getItem('ypt.currentBotId') || 0)
    const hit = bots.value.find((b) => b.id === saved)
    botId.value = (hit || bots.value[0])?.id || null
    if (botId.value) await load()
  } catch (e) {
    /* ignore */
  }
}

const onBotChange = () => {
  if (botId.value) localStorage.setItem('ypt.currentBotId', String(botId.value))
  load()
}

const load = async () => {
  if (!botId.value) return
  loading.value = true
  try {
    const res = await scheduleApi.list(botId.value)
    rows.value = res.data || []
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const openEditor = (row) => {
  if (row) {
    editing.value = {
      ...emptyRow(),
      ...row,
      extra_json: row.extra_json || '{}',
      interval_minutes: row.interval_minutes ?? 30,
      daily_time: row.daily_time || '09:30',
      cron_expr: row.cron_expr || '',
    }
    origin.value = { ...row }
  } else {
    editing.value = emptyRow()
    origin.value = {}
  }
  editorOpen.value = true
}

const save = async () => {
  const form = editing.value
  if (!form.content.trim()) {
    message.warning('内容不能为空')
    return
  }
  if (!String(form.target || '').trim()) {
    message.warning(`请填写 ${form.scene === 'group' ? 'group_openid' : 'user_openid'}`)
    return
  }
  if (form.kind !== 'text') {
    try {
      JSON.parse(form.extra_json || '{}')
    } catch (e) {
      message.error('附加参数不是合法 JSON')
      return
    }
  }

  const payload = {
    name: form.name || null,
    content: form.content,
    kind: form.kind,
    extra_json: form.extra_json || '{}',
    scene: form.scene,
    target: String(form.target).trim(),
    schedule_type: form.schedule_type,
    interval_minutes:
      form.schedule_type === 'interval' ? Number(form.interval_minutes) || null : null,
    daily_time: form.schedule_type === 'daily' ? form.daily_time : null,
    cron_expr: form.schedule_type === 'cron' ? form.cron_expr : null,
    enabled: form.enabled,
  }

  saving.value = true
  try {
    if (form.id) {
      await scheduleApi.update(form.id, payload)
    } else {
      await scheduleApi.create({ ...payload, bot_id: botId.value })
    }
    message.success('已保存')
    editorOpen.value = false
    await load()
  } catch (e) {
    /* 后端 400 的 detail 由 axios 拦截器统一提示 */
  } finally {
    saving.value = false
  }
}

const onToggle = async (row, enabled) => {
  try {
    const res = await scheduleApi.toggle(row.id, enabled)
    Object.assign(row, res.data || {})
    message.success(enabled ? '已启用' : '已停用')
  } catch (e) {
    await load()
  }
}

const onRun = async (row) => {
  if (runningId.value) return
  runningId.value = row.id
  try {
    const res = await scheduleApi.run(row.id)
    Object.assign(row, res.data || {})
    if (row.last_result === 'success') {
      message.success('已发送')
    } else {
      message.warning(`执行完成：${row.last_result || '未知结果'}`)
    }
    await load()
  } catch (e) {
    /* ignore */
  } finally {
    runningId.value = null
  }
}

const onDelete = async (row) => {
  try {
    await scheduleApi.remove(row.id)
    message.success('已删除')
    await load()
  } catch (e) {
    /* ignore */
  }
}

onMounted(loadBots)
</script>

<style scoped>
.title {
  font-weight: 500;
  color: var(--apple-text);
  margin-bottom: 4px;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}
.content {
  max-width: 360px;
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  white-space: pre-wrap;
  color: var(--apple-text-secondary);
  line-height: 1.6;
}
.danger {
  color: #ff3b30;
}
.disabled {
  color: var(--apple-text-tertiary);
  pointer-events: none;
}
.err {
  color: #ff3b30;
}
.empty {
  padding: 32px 0 20px;
}
.empty-title {
  font-size: 15px;
  font-weight: 500;
  color: var(--apple-text);
  margin-bottom: 6px;
}
.code,
.code :deep(textarea),
.code-input,
.code-input :deep(input) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
}
</style>
