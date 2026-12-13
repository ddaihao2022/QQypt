<template>
  <div class="api-keys">
    <a-card title="OpenAPI 密钥" :bordered="false">
      <template #extra>
        <a-button type="primary" @click="showAddModal">创建密钥</a-button>
      </template>
      
      <a-table :columns="columns" :data-source="keys" :loading="loading" row-key="id">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'key'">
            <a-typography-text copyable>{{ record.key }}</a-typography-text>
          </template>
          <template v-else-if="column.key === 'is_active'">
            <a-switch v-model:checked="record.is_active" @change="toggleActive(record)" />
          </template>
          <template v-else-if="column.key === 'action'">
            <a-space>
              <a-button type="link" size="small" @click="copyKey(record)">复制</a-button>
              <a-button type="link" size="small" danger @click="deleteKey(record)">删除</a-button>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>
    
    <a-modal v-model:open="modalVisible" title="创建 API 密钥" @ok="handleSubmit">
      <a-form :model="form" :label-col="{ span: 4 }">
        <a-form-item label="名称">
          <a-input v-model:value="form.name" placeholder="密钥名称（如：生产环境）" />
        </a-form-item>
        <a-form-item label="权限">
          <a-checkbox-group v-model:value="form.scopes">
            <a-checkbox value="bot:read">读取机器人</a-checkbox>
            <a-checkbox value="bot:write">写入机器人</a-checkbox>
            <a-checkbox value="message:send">发送消息</a-checkbox>
            <a-checkbox value="keyword:read">读取关键词</a-checkbox>
            <a-checkbox value="keyword:write">写入关键词</a-checkbox>
          </a-checkbox-group>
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
const keys = ref([])
const modalVisible = ref(false)

const form = reactive({
  name: '',
  scopes: ['bot:read', 'message:send'],
})

const columns = [
  { title: '名称', dataIndex: 'name', key: 'name' },
  { title: '密钥', key: 'key' },
  { title: '权限', dataIndex: 'scopes', key: 'scopes' },
  { title: '最后使用', dataIndex: 'last_used_at', key: 'last_used_at' },
  { title: '启用', key: 'is_active' },
  { title: '操作', key: 'action' },
]

const fetchKeys = async () => {
  loading.value = true
  try {
    const res = await api.get('/openapi/keys/')
    keys.value = res.data
  } catch (e) {
    message.error('加载失败')
  } finally {
    loading.value = false
  }
}

const showAddModal = () => {
  form.name = ''
  form.scopes = ['bot:read', 'message:send']
  modalVisible.value = true
}

const handleSubmit = async () => {
  try {
    const res = await api.post('/openapi/keys/', form)
    message.success('创建成功')
    message.info(`请保存您的密钥: ${res.data.key}`)
    modalVisible.value = false
    fetchKeys()
  } catch (e) {
    message.error('创建失败')
  }
}

const toggleActive = async (record) => {
  try {
    await api.put(`/openapi/keys/${record.id}`, { is_active: record.is_active })
    message.success('更新成功')
  } catch (e) {
    record.is_active = !record.is_active
  }
}

const copyKey = (record) => {
  navigator.clipboard.writeText(record.key)
  message.success('已复制到剪贴板')
}

const deleteKey = async (record) => {
  try {
    await api.delete(`/openapi/keys/${record.id}`)
    message.success('删除成功')
    fetchKeys()
  } catch (e) {
    message.error('删除失败')
  }
}

onMounted(() => {
  fetchKeys()
})
</script>
