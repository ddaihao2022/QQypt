<template>
  <div>
    <PageHeader
      title="登录与审计日志"
      subtitle="登录日志连失败尝试一起记；审计日志只记敏感操作（权限变更、插件审核）"
    >
      <template #extra>
        <a-button :loading="loading" @click="reload">刷新</a-button>
      </template>
    </PageHeader>

    <a-tabs v-model:activeKey="tab" @change="reload">
      <a-tab-pane key="login" tab="登录日志" />
      <a-tab-pane key="audit" tab="审计日志" />
    </a-tabs>

    <!-- 登录日志 -->
    <template v-if="tab === 'login'">
      <a-space style="margin-bottom: 12px" wrap>
        <a-input-search
          v-model:value="loginQuery"
          placeholder="按用户名搜"
          style="width: 220px"
          allow-clear
          @search="reload"
        />
        <a-radio-group v-model:value="loginFilter" button-style="solid" @change="reload">
          <a-radio-button value="">全部</a-radio-button>
          <a-radio-button value="success">成功</a-radio-button>
          <a-radio-button value="fail">失败</a-radio-button>
        </a-radio-group>
        <span class="muted">共 {{ loginTotal }} 条 · 其中失败 {{ loginFailed }} 条</span>
      </a-space>

      <a-table
        :columns="loginColumns"
        :data-source="loginRows"
        :loading="loading"
        row-key="id"
        size="middle"
        :pagination="pagination"
        @change="onTableChange"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'result'">
            <a-badge
              :status="record.success ? 'success' : 'error'"
              :text="record.success ? '成功' : '失败'"
            />
            <div v-if="record.reason" class="muted">{{ record.reason }}</div>
          </template>
          <template v-else-if="column.key === 'time'">
            {{ formatTime(record.created_at) }}
          </template>
          <template v-else-if="column.key === 'ua'">
            <span class="muted ua">{{ record.user_agent || '-' }}</span>
          </template>
        </template>
      </a-table>
    </template>

    <!-- 审计日志 -->
    <template v-else>
      <a-space style="margin-bottom: 12px" wrap>
        <a-input-search
          v-model:value="auditQuery"
          placeholder="按操作人或动作搜"
          style="width: 260px"
          allow-clear
          @search="reload"
        />
        <span class="muted">共 {{ auditTotal }} 条</span>
      </a-space>

      <a-table
        :columns="auditColumns"
        :data-source="auditRows"
        :loading="loading"
        row-key="id"
        size="middle"
        :pagination="pagination"
        @change="onTableChange"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'action'">
            <a-tag :color="actionColor(record.action)">{{ record.action }}</a-tag>
          </template>
          <template v-else-if="column.key === 'detail'">
            <code class="detail">{{ record.detail || '-' }}</code>
          </template>
          <template v-else-if="column.key === 'time'">
            {{ formatTime(record.created_at) }}
          </template>
        </template>
      </a-table>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { formatServerTime } from '@/utils/time'
import PageHeader from '@/components/PageHeader.vue'
import { insightsApi } from '@/api/insights'

const tab = ref('login')
const loading = ref(false)
const page = ref(1)
const pageSize = ref(20)

const loginRows = ref([])
const loginTotal = ref(0)
const loginFailed = ref(0)
const loginQuery = ref('')
const loginFilter = ref('')

const auditRows = ref([])
const auditTotal = ref(0)
const auditQuery = ref('')

const loginColumns = [
  { title: '时间', key: 'time', width: 170 },
  { title: '用户名', dataIndex: 'username', key: 'username', width: 160 },
  { title: '结果', key: 'result', width: 160 },
  { title: 'IP', dataIndex: 'ip', key: 'ip', width: 140 },
  { title: '客户端', key: 'ua' },
]

const auditColumns = [
  { title: '时间', key: 'time', width: 170 },
  { title: '操作人', dataIndex: 'username', key: 'username', width: 140 },
  { title: '动作', key: 'action', width: 210 },
  { title: '对象', dataIndex: 'target', key: 'target', width: 160 },
  { title: '详情', key: 'detail' },
  { title: 'IP', dataIndex: 'ip_address', key: 'ip', width: 140 },
]

const pagination = computed(() => ({
  current: page.value,
  pageSize: pageSize.value,
  total: tab.value === 'login' ? loginTotal.value : auditTotal.value,
  showSizeChanger: true,
  pageSizeOptions: ['20', '50', '100'],
  showTotal: (t) => `共 ${t} 条`,
}))

const formatTime = (v) => formatServerTime(v)

const actionColor = (action) => {
  if (!action) return 'default'
  if (action.startsWith('plugin')) return 'blue'
  if (action.startsWith('moderator')) return 'red'
  if (action.startsWith('user')) return 'orange'
  return 'default'
}

const loadLogin = async () => {
  const res = await insightsApi.loginLogs({
    q: loginQuery.value || undefined,
    success: loginFilter.value === 'success' ? true : loginFilter.value === 'fail' ? false : undefined,
    skip: (page.value - 1) * pageSize.value,
    limit: pageSize.value,
  })
  const data = res.data || {}
  loginRows.value = data.items || []
  loginTotal.value = data.total || 0
  loginFailed.value = data.failed || 0
}

const loadAudit = async () => {
  const res = await insightsApi.auditLogs({
    q: auditQuery.value || undefined,
    skip: (page.value - 1) * pageSize.value,
    limit: pageSize.value,
  })
  const data = res.data || {}
  auditRows.value = data.items || []
  auditTotal.value = data.total || 0
}

const reload = async () => {
  loading.value = true
  try {
    if (tab.value === 'login') await loadLogin()
    else await loadAudit()
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const onTableChange = (p) => {
  page.value = p.current
  pageSize.value = p.pageSize
  reload()
}

onMounted(reload)
</script>

<style scoped>
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.ua {
  display: inline-block;
  max-width: 420px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
}
.detail {
  font-size: 11.5px;
  color: var(--apple-text-secondary);
  word-break: break-all;
}
</style>
