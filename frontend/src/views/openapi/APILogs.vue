<template>
  <div class="api-logs">
    <a-card title="OpenAPI 调用日志" :bordered="false">
      <template #extra>
        <a-space>
          <a-range-picker v-model:value="dateRange" @change="fetchLogs" />
          <a-button @click="fetchLogs">刷新</a-button>
        </a-space>
      </template>
      
      <a-table :columns="columns" :data-source="logs" :loading="loading" row-key="id" :pagination="pagination">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'status_code'">
            <a-tag :color="record.status_code < 300 ? 'green' : record.status_code < 400 ? 'blue' : 'red'">
              {{ record.status_code }}
            </a-tag>
          </template>
          <template v-else-if="column.key === 'payload'">
            <a-button type="link" size="small" @click="showDetail(record)">查看</a-button>
          </template>
        </template>
      </a-table>
    </a-card>
    
    <a-modal v-model:open="detailVisible" title="请求详情" width="800px" :footer="null">
      <a-descriptions :column="1">
        <a-descriptions-item label="端点">{{ currentLog?.endpoint }}</a-descriptions-item>
        <a-descriptions-item label="方法">{{ currentLog?.method }}</a-descriptions-item>
        <a-descriptions-item label="IP">{{ currentLog?.ip_address }}</a-descriptions-item>
        <a-descriptions-item label="请求">
          <pre style="background: #f5f5f5; padding: 8px; overflow: auto; max-height: 200px">{{ formatJson(currentLog?.payload) }}</pre>
        </a-descriptions-item>
        <a-descriptions-item label="响应">
          <pre style="background: #f5f5f5; padding: 8px; overflow: auto; max-height: 200px">{{ formatJson(currentLog?.response) }}</pre>
        </a-descriptions-item>
      </a-descriptions>
    </a-modal>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'

const loading = ref(false)
const logs = ref([])
const dateRange = ref([])
const detailVisible = ref(false)
const currentLog = ref(null)

const pagination = reactive({
  current: 1,
  pageSize: 20,
  total: 0,
  onChange: (page) => {
    pagination.current = page
    fetchLogs()
  },
})

const columns = [
  { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 180 },
  { title: '端点', dataIndex: 'endpoint', key: 'endpoint' },
  { title: '方法', dataIndex: 'method', key: 'method', width: 80 },
  { title: '状态', key: 'status_code', width: 80 },
  { title: 'IP', dataIndex: 'ip_address', key: 'ip_address', width: 140 },
  { title: '详情', key: 'payload', width: 80 },
]

const fetchLogs = async () => {
  loading.value = true
  try {
    const params = { skip: (pagination.current - 1) * pagination.pageSize, limit: pagination.pageSize }
    if (dateRange.value?.length === 2) {
      params.start_date = dateRange.value[0].format('YYYY-MM-DD')
      params.end_date = dateRange.value[1].format('YYYY-MM-DD')
    }
    const res = await api.get('/openapi/logs/', { params })
    logs.value = res.data.items || res.data
    pagination.total = res.data.total || logs.value.length
  } catch (e) {
    message.error('加载失败')
  } finally {
    loading.value = false
  }
}

const showDetail = (record) => {
  currentLog.value = record
  detailVisible.value = true
}

const formatJson = (str) => {
  try {
    return JSON.stringify(JSON.parse(str), null, 2)
  } catch {
    return str || ''
  }
}

onMounted(() => {
  fetchLogs()
})
</script>
