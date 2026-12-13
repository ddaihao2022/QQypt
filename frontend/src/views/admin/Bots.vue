<template>
  <div>
    <PageHeader
      title="机器人总览"
      subtitle="跨用户查看所有接入的机器人：WebSocket 看长连接状态，Webhook 看回调是否已验证，收发量为开通以来的累计值"
    >
      <template #extra>
        <a-input-search
          v-model:value="query"
          placeholder="按 AppID 模糊搜索"
          style="width: 200px"
          allow-clear
          @search="reloadFromFirst"
        />
        <a-select
          v-model:value="transportFilter"
          style="width: 130px"
          :options="transportFilterOptions"
          @change="reloadFromFirst"
        />
        <a-select
          v-model:value="statusFilter"
          style="width: 130px"
          :options="statusFilterOptions"
          @change="reloadFromFirst"
        />
        <a-button @click="load" :loading="loading">刷新</a-button>
        <span class="muted">共 {{ pagination.total }} 个机器人</span>
      </template>
    </PageHeader>

    <a-table
      :columns="columns"
      :data-source="bots"
      :loading="loading"
      row-key="id"
      size="middle"
      :pagination="pagination"
      :scroll="{ x: 1350 }"
      @change="onTableChange"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'owner'">
          <div>{{ record.owner || '-' }}</div>
          <div class="muted">UID {{ record.user_id ?? '-' }}</div>
        </template>

        <template v-else-if="column.key === 'appid'">
          <code class="appid">{{ record.appid || '-' }}</code>
        </template>

        <template v-else-if="column.key === 'name'">
          <div class="name">{{ record.name || '未命名' }}</div>
          <div class="muted ellipsis">{{ record.remark || '无备注' }}</div>
        </template>

        <template v-else-if="column.key === 'transport'">
          <a-tag :color="record.transport === 'websocket' ? 'green' : 'blue'">
            {{ record.transport === 'websocket' ? 'websocket' : 'webhook' }}
          </a-tag>
        </template>

        <template v-else-if="column.key === 'online'">
          <a-tag :color="onlineInfo(record).color">{{ onlineInfo(record).text }}</a-tag>
        </template>

        <template v-else-if="column.key === 'traffic'">
          <div>收 {{ record.message_received ?? 0 }}</div>
          <div class="muted">发 {{ record.message_sent ?? 0 }}</div>
        </template>

        <template v-else-if="column.key === 'last_event_at'">
          <div>{{ formatTime(record.last_event_at) }}</div>
          <a-tooltip v-if="record.last_error" :title="record.last_error">
            <div class="danger ellipsis">最近有报错</div>
          </a-tooltip>
        </template>

        <template v-else-if="column.key === 'status'">
          <a-tag :color="statusColor(record.status)">{{ statusLabel(record.status) }}</a-tag>
        </template>

        <template v-else-if="column.key === 'action'">
          <a-space :size="8">
            <a-popconfirm
              :title="record.status === 'active' ? '停用后该机器人不再响应任何事件，确认？' : '确认启用该机器人？'"
              @confirm="toggleStatus(record)"
            >
              <a :class="{ danger: record.status === 'active' }">
                {{ record.status === 'active' ? '停用' : '启用' }}
              </a>
            </a-popconfirm>
            <a-popconfirm
              title="删除机器人会一并删除它的事件与插件安装，确认？"
              ok-text="删除"
              :ok-button-props="{ danger: true }"
              @confirm="remove(record)"
            >
              <a class="danger">删除</a>
            </a-popconfirm>
          </a-space>
        </template>
      </template>
    </a-table>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { message } from 'ant-design-vue'
import dayjs from 'dayjs'
import PageHeader from '@/components/PageHeader.vue'
import { adminApi } from '@/api/admin'

const loading = ref(false)
const submitting = ref(null)

const bots = ref([])
const query = ref('')
const transportFilter = ref('')
const statusFilter = ref('')

const pagination = reactive({
  current: 1,
  pageSize: 20,
  total: 0,
  showSizeChanger: true,
  pageSizeOptions: ['10', '20', '50', '100'],
  showTotal: (t) => `共 ${t} 条`,
})

const transportFilterOptions = [
  { label: '全部通道', value: '' },
  { label: 'webhook', value: 'webhook' },
  { label: 'websocket', value: 'websocket' },
]

const statusFilterOptions = [
  { label: '全部状态', value: '' },
  { label: 'active 运行中', value: 'active' },
  { label: 'inactive 已停用', value: 'inactive' },
  { label: 'trial 试用', value: 'trial' },
  { label: 'expired 已过期', value: 'expired' },
]

const columns = [
  { title: 'ID', dataIndex: 'id', key: 'id', width: 70 },
  { title: '归属用户', key: 'owner', width: 140 },
  { title: 'AppID', key: 'appid', width: 170 },
  { title: '名称 / 备注', key: 'name', width: 200 },
  { title: '通道', key: 'transport', width: 110 },
  { title: '在线状态', key: 'online', width: 110 },
  { title: '收发量', key: 'traffic', width: 100 },
  { title: '最近事件', key: 'last_event_at', width: 150 },
  { title: '状态', key: 'status', width: 100 },
  { title: '操作', key: 'action', width: 130, fixed: 'right' },
]

const STATUS_LABEL = { active: '运行中', inactive: '已停用', trial: '试用', expired: '已过期' }
const statusLabel = (s) => STATUS_LABEL[s] || s || '-'
const statusColor = (s) =>
  ({ active: 'green', trial: 'blue', expired: 'red', inactive: 'default' }[s] || 'default')

const WS_LABEL = { online: 'WS 在线', offline: 'WS 离线', connecting: 'WS 连接中', error: 'WS 异常' }
const WS_COLOR = { online: 'green', offline: 'default', connecting: 'blue', error: 'red' }

const onlineInfo = (record) => {
  if (record.transport === 'websocket') {
    const s = record.ws_status || 'offline'
    return { text: WS_LABEL[s] || s, color: WS_COLOR[s] || 'default' }
  }
  return record.callback_verified
    ? { text: '回调已验证', color: 'green' }
    : { text: '回调未验证', color: 'orange' }
}

const formatTime = (v) => (v ? dayjs(v).format('YYYY-MM-DD HH:mm') : '-')

// 拦截器已统一提示后端 detail，这里只兜网络异常/无响应
const fallback = (e) => {
  if (!e?.response) message.error('网络异常，请检查连接后重试')
}

const load = async () => {
  loading.value = true
  try {
    const res = await adminApi.listBots({
      q: query.value.trim() || undefined,
      transport: transportFilter.value || undefined,
      status: statusFilter.value || undefined,
      skip: (pagination.current - 1) * pagination.pageSize,
      limit: pagination.pageSize,
    })
    const data = res.data || {}
    bots.value = Array.isArray(data.items) ? data.items : []
    pagination.total = data.total ?? bots.value.length
    if (!bots.value.length && pagination.current > 1 && pagination.total > 0) {
      pagination.current = 1
      await load()
    }
  } catch (e) {
    fallback(e)
  } finally {
    loading.value = false
  }
}

const reloadFromFirst = () => {
  pagination.current = 1
  load()
}

const onTableChange = (pag) => {
  pagination.current = pag?.current || 1
  pagination.pageSize = pag?.pageSize || 20
  load()
}

const toggleStatus = async (record) => {
  const next = record.status === 'active' ? 'inactive' : 'active'
  submitting.value = record.id
  try {
    await adminApi.updateBot(record.id, { status: next })
    record.status = next
    message.success(next === 'active' ? '已启用' : '已停用')
    await load()
  } catch (e) {
    fallback(e)
    await load()
  } finally {
    submitting.value = null
  }
}

const remove = async (record) => {
  submitting.value = record.id
  try {
    await adminApi.removeBot(record.id)
    message.success('已删除')
    await load()
  } catch (e) {
    fallback(e)
  } finally {
    submitting.value = null
  }
}

onMounted(load)
</script>

<style scoped>
.name {
  font-weight: 500;
}
.appid {
  font-size: 12px;
  background: var(--apple-bg);
  padding: 2px 6px;
  border-radius: 4px;
}
.ellipsis {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.danger {
  color: #ff4d4f;
}
</style>
