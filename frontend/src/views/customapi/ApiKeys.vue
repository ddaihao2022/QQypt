<template>
  <div>
    <PageHeader
      title="出站密钥"
      subtitle="外部系统拿这里的密钥直接调平台发消息；密钥只在创建时完整显示一次，平台只存摘要"
    >
      <template #extra>
        <a-button type="primary" @click="openCreate">
          <template #icon><PlusOutlined /></template>
          新建密钥
        </a-button>
        <a-button @click="loadKeys" :loading="loading">刷新</a-button>
        <a-button @click="loadLogs" :loading="logLoading">查看调用日志</a-button>
      </template>
    </PageHeader>

    <a-table
      :columns="columns"
      :data-source="keys"
      :loading="loading"
      row-key="id"
      size="middle"
      :pagination="false"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'name'">
          <div class="key-name">{{ record.name }}</div>
          <div class="key-masked">{{ record.key_masked }}</div>
        </template>
        <template v-else-if="column.key === 'scopes'">
          <a-tag v-for="s in record.scopes" :key="s" :color="s === 'send' ? 'blue' : 'green'">
            {{ scopeLabel(s) }}
          </a-tag>
        </template>
        <template v-else-if="column.key === 'enabled'">
          <a-badge
            :status="record.enabled ? 'success' : 'default'"
            :text="record.enabled ? '启用' : '停用'"
          />
        </template>
        <template v-else-if="column.key === 'usage'">
          {{ record.call_count }} 次
          <div class="muted">{{ record.last_used_at ? formatTime(record.last_used_at) : '从未调用' }}</div>
        </template>
        <template v-else-if="column.key === 'action'">
          <a-space>
            <a @click="toggleKey(record)">{{ record.enabled ? '停用' : '启用' }}</a>
            <a-popconfirm title="删除后调用方会立刻失效，确认？" @confirm="removeKey(record)">
              <a class="danger">删除</a>
            </a-popconfirm>
          </a-space>
        </template>
      </template>
    </a-table>

    <a-card v-if="logs.length" title="最近调用" style="margin-top: 24px" size="small">
      <a-table
        :columns="logColumns"
        :data-source="logs"
        row-key="id"
        size="small"
        :pagination="{ pageSize: 10 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'status'">
            <a-tag :color="statusColor(record.status_code)">{{ record.status_code || '-' }}</a-tag>
          </template>
          <template v-else-if="column.key === 'payload'">
            <code class="payload">{{ shorten(record.payload) }}</code>
          </template>
        </template>
      </a-table>
    </a-card>

    <a-card title="怎么调" style="margin-top: 24px" size="small">
      <a-tabs size="small">
        <a-tab-pane key="send" tab="发消息">
          <pre class="code">{{ sendExample }}</pre>
        </a-tab-pane>
        <a-tab-pane key="bots" tab="读机器人列表">
          <pre class="code">{{ botsExample }}</pre>
        </a-tab-pane>
      </a-tabs>
    </a-card>

    <a-modal v-model:open="createOpen" title="新建密钥" @ok="createKey" :confirm-loading="creating">
      <a-form layout="vertical">
        <a-form-item label="备注名" required>
          <a-input v-model:value="form.name" placeholder="例如：我的网站后台" />
        </a-form-item>
        <a-form-item label="权限范围">
          <a-checkbox-group v-model:value="form.scopes" :options="scopeOptions" />
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal
      v-model:open="createdOpen"
      title="密钥已生成（只显示这一次）"
      :footer="null"
      :mask-closable="false"
    >
      <a-alert type="warning" show-icon message="现在复制走，关闭后无法再次查看" />
      <div class="secret-box">
        <code>{{ createdKey }}</code>
        <a-button size="small" @click="copy(createdKey)">复制</a-button>
      </div>
      <a-button type="primary" block @click="createdOpen = false">我已保存</a-button>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { formatServerTime } from '@/utils/time'
import { message } from 'ant-design-vue'
import { PlusOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { openapiApi } from '@/api/openapi'

const loading = ref(false)
const logLoading = ref(false)
const creating = ref(false)
const keys = ref([])
const logs = ref([])

const createOpen = ref(false)
const createdOpen = ref(false)
const createdKey = ref('')
const form = ref({ name: '', scopes: ['send'] })

const scopeOptions = [
  { label: '发送消息（send）', value: 'send' },
  { label: '读取机器人列表（read）', value: 'read' },
]

const columns = [
  { title: '名称', key: 'name', width: 220 },
  { title: '权限', key: 'scopes', width: 200 },
  { title: '状态', key: 'enabled', width: 100 },
  { title: '调用量', key: 'usage', width: 160 },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 170,
    customRender: ({ text }) => formatTime(text) },
  { title: '操作', key: 'action', width: 140 },
]

const logColumns = [
  { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 170,
    customRender: ({ text }) => formatTime(text) },
  { title: '方法', dataIndex: 'method', key: 'method', width: 80 },
  { title: '端点', dataIndex: 'endpoint', key: 'endpoint' },
  { title: '状态', key: 'status', width: 90 },
  { title: '参数', key: 'payload' },
  { title: 'IP', dataIndex: 'ip_address', key: 'ip', width: 130 },
]

const baseUrl = computed(() => window.location.origin)

const sendExample = computed(() => `curl -X POST '${baseUrl.value}/api/v1/openapi/v1/send_message' \\
  -H 'X-API-Key: sk-你的密钥' \\
  -H 'Content-Type: application/json' \\
  -d '{
    "bot_id": 1,
    "scene": "group",
    "target": "群 group_openid",
    "content": "来自外部系统的消息"
  }'`)

const botsExample = computed(() => `curl '${baseUrl.value}/api/v1/openapi/v1/bots' \\
  -H 'X-API-Key: sk-你的密钥'`)

const scopeLabel = (s) => ({ send: '发消息', read: '读列表' }[s] || s)

const formatTime = (v) => formatServerTime(v)

const statusColor = (code) => {
  if (!code) return 'default'
  if (code < 300) return 'green'
  if (code < 500) return 'orange'
  return 'red'
}

const shorten = (obj) => {
  if (!obj) return '-'
  const text = JSON.stringify(obj)
  return text.length > 60 ? `${text.slice(0, 60)}…` : text
}

const loadKeys = async () => {
  loading.value = true
  try {
    const res = await openapiApi.keys()
    keys.value = res.data?.keys || []
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    loading.value = false
  }
}

const loadLogs = async () => {
  logLoading.value = true
  try {
    const res = await openapiApi.logs({ limit: 50 })
    logs.value = res.data || []
    if (!logs.value.length) message.info('还没有调用记录')
  } catch (e) {
    /* ignore */
  } finally {
    logLoading.value = false
  }
}

const openCreate = () => {
  form.value = { name: '', scopes: ['send'] }
  createOpen.value = true
}

const createKey = async () => {
  if (!form.value.name.trim()) {
    message.warning('请填备注名')
    return
  }
  creating.value = true
  try {
    const res = await openapiApi.createKey({
      name: form.value.name.trim(),
      scopes: form.value.scopes,
    })
    createdKey.value = res.data?.key || ''
    createOpen.value = false
    createdOpen.value = true
    await loadKeys()
  } catch (e) {
    /* ignore */
  } finally {
    creating.value = false
  }
}

const toggleKey = async (record) => {
  try {
    await openapiApi.updateKey(record.id, { enabled: !record.enabled })
    message.success(record.enabled ? '已停用' : '已启用')
    await loadKeys()
  } catch (e) {
    /* ignore */
  }
}

const removeKey = async (record) => {
  try {
    await openapiApi.removeKey(record.id)
    message.success('已删除')
    await loadKeys()
  } catch (e) {
    /* ignore */
  }
}

const copy = async (text) => {
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制')
  } catch (e) {
    message.warning('浏览器不允许自动复制，请手动选中')
  }
}

onMounted(loadKeys)
</script>

<style scoped>
.key-name {
  font-weight: 500;
}
.key-masked,
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.danger {
  color: #ff4d4f;
}
.secret-box {
  display: flex;
  gap: 8px;
  align-items: center;
  margin: 12px 0 16px;
  padding: 10px 12px;
  background: var(--apple-bg);
  border-radius: 6px;
  word-break: break-all;
}
.code {
  background: var(--apple-bg);
  padding: 12px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  overflow-x: auto;
}
.payload {
  font-size: 12px;
  color: var(--apple-text-secondary);
}
</style>
