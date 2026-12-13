<template>
  <div class="webhook-forward">
    <a-card title="Webhook 转发" :bordered="false">
      <template #extra>
        <a-button type="primary" @click="showAddModal">添加转发</a-button>
      </template>
      
      <a-table :columns="columns" :data-source="forwards" :loading="loading" row-key="id">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'enabled'">
            <a-switch v-model:checked="record.enabled" @change="toggleEnabled(record)" />
          </template>
          <template v-else-if="column.key === 'action'">
            <a-space>
              <a-button type="link" size="small" @click="editForward(record)">编辑</a-button>
              <a-button type="link" size="small" danger @click="deleteForward(record)">删除</a-button>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>
    
    <a-modal v-model:open="modalVisible" :title="editingForward ? '编辑转发' : '添加转发'" @ok="handleSubmit">
      <a-form :model="form" :label-col="{ span: 4 }">
        <a-form-item label="机器人">
          <a-select v-model:value="form.bot_id" placeholder="选择机器人">
            <a-select-option v-for="bot in bots" :key="bot.id" :value="bot.id">{{ bot.bot_name }}</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="转发URL">
          <a-input v-model:value="form.target_url" placeholder="https://example.com/webhook" />
        </a-form-item>
        <a-form-item label="事件类型">
          <a-select mode="multiple" v-model:value="form.event_types" placeholder="选择要转发的事件">
            <a-select-option value="message">消息</a-select-option>
            <a-select-option value="group_at">群@消息</a-select-option>
            <a-select-option value="friend_add">好友添加</a-select-option>
            <a-select-option value="group_join">群成员增加</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="密钥">
          <a-input v-model:value="form.secret" placeholder="Webhook 签名密钥（可选）" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'

const loading = ref(false)
const forwards = ref([])
const bots = ref([])
const modalVisible = ref(false)
const editingForward = ref(null)

const form = reactive({
  bot_id: null,
  target_url: '',
  event_types: ['message'],
  secret: '',
})

const columns = [
  { title: '机器人', dataIndex: ['bot', 'bot_name'], key: 'bot_name' },
  { title: '转发URL', dataIndex: 'target_url', key: 'target_url', ellipsis: true },
  { title: '事件', dataIndex: 'event_types', key: 'event_types' },
  { title: '转发次数', dataIndex: 'forward_count', key: 'forward_count' },
  { title: '启用', key: 'enabled' },
  { title: '操作', key: 'action' },
]

const fetchForwards = async () => {
  loading.value = true
  try {
    const res = await api.get('/webhook/forwards/')
    forwards.value = res.data
  } catch (e) {
    message.error('加载失败')
  } finally {
    loading.value = false
  }
}

const fetchBots = async () => {
  try {
    const res = await api.get('/bots/')
    bots.value = res.data
    if (bots.value.length && !form.bot_id) {
      form.bot_id = bots.value[0].id
    }
  } catch (e) {}
}

const showAddModal = () => {
  editingForward.value = null
  Object.assign(form, { bot_id: bots.value[0]?.id, target_url: '', event_types: ['message'], secret: '' })
  modalVisible.value = true
}

const editForward = (record) => {
  editingForward.value = record
  Object.assign(form, record)
  modalVisible.value = true
}

const handleSubmit = async () => {
  try {
    if (editingForward.value) {
      await api.put(`/webhook/forwards/${editingForward.value.id}`, form)
    } else {
      await api.post('/webhook/forwards/', form)
    }
    message.success('保存成功')
    modalVisible.value = false
    fetchForwards()
  } catch (e) {
    message.error('保存失败')
  }
}

const toggleEnabled = async (record) => {
  try {
    await api.put(`/webhook/forwards/${record.id}`, { enabled: record.enabled })
    message.success('更新成功')
  } catch (e) {
    record.enabled = !record.enabled
  }
}

const deleteForward = async (record) => {
  try {
    await api.delete(`/webhook/forwards/${record.id}`)
    message.success('删除成功')
    fetchForwards()
  } catch (e) {
    message.error('删除失败')
  }
}

onMounted(() => {
  fetchBots()
  fetchForwards()
})
</script>
