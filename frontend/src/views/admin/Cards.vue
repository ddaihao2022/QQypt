<template>
  <div class="admin-cards">
    <a-card title="充值卡管理" :bordered="false">
      <template #extra>
        <a-button type="primary" @click="showGenerateModal">生成充值卡</a-button>
      </template>
      
      <a-table :columns="columns" :data-source="cards" :loading="loading" row-key="id">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'status'">
            <a-tag :color="record.status === 'unused' ? 'green' : 'red'">{{ record.status }}</a-tag>
          </template>
          <template v-else-if="column.key === 'action'">
            <a-space>
              <a-button type="link" size="small" @click="copyCard(record)">复制</a-button>
              <a-button type="link" size="small" danger @click="deleteCard(record)">删除</a-button>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>
    
    <a-modal v-model:open="generateVisible" title="生成充值卡" @ok="generateCards">
      <a-form :model="form" :label-col="{ span: 6 }">
        <a-form-item label="面额">
          <a-input-number v-model:value="form.amount" :min="1" :max="10000" style="width: 100%" />
        </a-form-item>
        <a-form-item label="数量">
          <a-input-number v-model:value="form.count" :min="1" :max="100" style="width: 100%" />
        </a-form-item>
        <a-form-item label="类型">
          <a-select v-model:value="form.type">
            <a-select-option value="balance">余额</a-select-option>
            <a-select-option value="quota">配额</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="有效期">
          <a-input-number v-model:value="form.valid_days" :min="1" :max="365" addon-after="天" style="width: 100%" />
        </a-form-item>
      </a-form>
    </a-modal>
    
    <a-modal v-model:open="resultVisible" title="生成结果" width="600px" @ok="resultVisible = false">
      <p>已成功生成 {{ generatedCards.length }} 张充值卡：</p>
      <a-textarea :value="generatedCards.join('\n')" :rows="10" readonly />
    </a-modal>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'

const loading = ref(false)
const cards = ref([])
const generateVisible = ref(false)
const resultVisible = ref(false)
const generatedCards = ref([])

const form = reactive({
  amount: 100,
  count: 10,
  type: 'balance',
  valid_days: 30,
})

const columns = [
  { title: '卡号', dataIndex: 'code', key: 'code' },
  { title: '面额', dataIndex: 'amount', key: 'amount' },
  { title: '类型', dataIndex: 'type', key: 'type' },
  { title: '状态', key: 'status' },
  { title: '使用者', dataIndex: 'used_by', key: 'used_by' },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at' },
  { title: '操作', key: 'action' },
]

const fetchCards = async () => {
  loading.value = true
  try {
    const res = await api.get('/admin/cards/')
    cards.value = res.data.items || res.data
  } catch (e) {
    message.error('加载失败')
  } finally {
    loading.value = false
  }
}

const showGenerateModal = () => {
  generateVisible.value = true
}

const generateCards = async () => {
  try {
    const res = await api.post('/admin/cards/generate', form)
    generatedCards.value = res.data.cards
    generateVisible.value = false
    resultVisible.value = true
    fetchCards()
  } catch (e) {
    message.error('生成失败')
  }
}

const copyCard = (record) => {
  navigator.clipboard.writeText(record.code)
  message.success('已复制')
}

const deleteCard = async (record) => {
  try {
    await api.delete(`/admin/cards/${record.id}`)
    message.success('删除成功')
    fetchCards()
  } catch (e) {
    message.error('删除失败')
  }
}

onMounted(() => {
  fetchCards()
})
</script>
