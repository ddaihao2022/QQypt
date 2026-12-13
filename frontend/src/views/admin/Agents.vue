<template>
  <div class="admin-agents">
    <a-card title="代理列表" :bordered="false">
      <template #extra>
        <a-space>
          <a-input-search v-model:value="search" placeholder="搜索代理" style="width: 200px" @search="fetchAgents" />
          <a-button @click="fetchAgents">刷新</a-button>
        </a-space>
      </template>
      
      <a-table :columns="columns" :data-source="agents" :loading="loading" row-key="id">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'action'">
            <a-space>
              <a-button type="link" size="small" @click="showCommission(record)">佣金明细</a-button>
              <a-button type="link" size="small" @click="editLevel(record)">调整等级</a-button>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>
    
    <a-modal v-model:open="commissionVisible" title="佣金明细" width="900px" :footer="null">
      <a-table :columns="commissionColumns" :data-source="commissionLogs" :loading="commissionLoading" row-key="id" />
    </a-modal>
    
    <a-modal v-model:open="levelVisible" title="调整代理等级" @ok="confirmLevel">
      <a-form :label-col="{ span: 6 }">
        <a-form-item label="代理等级">
          <a-select v-model:value="selectedLevel">
            <a-select-option v-for="level in levels" :key="level.id" :value="level.id">{{ level.name }} ({{ level.commission_rate }}%)</a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'

const loading = ref(false)
const commissionLoading = ref(false)
const agents = ref([])
const search = ref('')
const levels = ref([])
const commissionVisible = ref(false)
const levelVisible = ref(false)
const currentAgent = ref(null)
const commissionLogs = ref([])
const selectedLevel = ref(null)

const columns = [
  { title: 'ID', dataIndex: 'id', key: 'id', width: 60 },
  { title: '用户名', dataIndex: 'username', key: 'username' },
  { title: '代理等级', dataIndex: 'level_name', key: 'level_name' },
  { title: '下级用户', dataIndex: 'subuser_count', key: 'subuser_count' },
  { title: '累计佣金', dataIndex: 'total_commission', key: 'total_commission' },
  { title: '待结算', dataIndex: 'pending_commission', key: 'pending_commission' },
  { title: '注册时间', dataIndex: 'created_at', key: 'created_at' },
  { title: '操作', key: 'action', width: 150 },
]

const commissionColumns = [
  { title: '时间', dataIndex: 'created_at', key: 'created_at' },
  { title: '来源用户', dataIndex: 'source_user', key: 'source_user' },
  { title: '订单金额', dataIndex: 'order_amount', key: 'order_amount' },
  { title: '佣金', dataIndex: 'commission', key: 'commission' },
  { title: '状态', dataIndex: 'status', key: 'status' },
]

const fetchAgents = async () => {
  loading.value = true
  try {
    const params = {}
    if (search.value) params.search = search.value
    const res = await api.get('/admin/agents/', { params })
    agents.value = res.data.items || res.data
  } catch (e) {
    message.error('加载失败')
  } finally {
    loading.value = false
  }
}

const fetchLevels = async () => {
  try {
    const res = await api.get('/agent/levels/')
    levels.value = res.data
  } catch (e) {}
}

const showCommission = async (record) => {
  currentAgent.value = record
  commissionVisible.value = true
  commissionLoading.value = true
  try {
    const res = await api.get(`/admin/agents/${record.id}/commissions/`)
    commissionLogs.value = res.data
  } catch (e) {
    message.error('加载失败')
  } finally {
    commissionLoading.value = false
  }
}

const editLevel = (record) => {
  currentAgent.value = record
  selectedLevel.value = record.agent_level_id
  levelVisible.value = true
}

const confirmLevel = async () => {
  try {
    await api.put(`/admin/agents/${currentAgent.value.id}`, { level_id: selectedLevel.value })
    message.success('更新成功')
    levelVisible.value = false
    fetchAgents()
  } catch (e) {
    message.error('更新失败')
  }
}

onMounted(() => {
  fetchAgents()
  fetchLevels()
})
</script>
