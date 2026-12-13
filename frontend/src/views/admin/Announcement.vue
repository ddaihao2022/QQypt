<template>
  <div class="admin-announcement">
    <a-card title="公告管理" :bordered="false">
      <template #extra>
        <a-button type="primary" @click="showEditModal(null)">发布公告</a-button>
      </template>
      
      <a-table :columns="columns" :data-source="announcements" :loading="loading" row-key="id">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'status'">
            <a-switch :checked="record.status === 'published'" @change="toggleStatus(record)" />
          </template>
          <template v-else-if="column.key === 'action'">
            <a-space>
              <a-button type="link" size="small" @click="showEditModal(record)">编辑</a-button>
              <a-button type="link" size="small" danger @click="deleteAnnouncement(record)">删除</a-button>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>
    
    <a-modal v-model:open="editVisible" :title="editingId ? '编辑公告' : '发布公告'" @ok="saveAnnouncement" width="700px">
      <a-form :model="form" :label-col="{ span: 4 }">
        <a-form-item label="标题" required>
          <a-input v-model:value="form.title" placeholder="公告标题" />
        </a-form-item>
        <a-form-item label="类型">
          <a-select v-model:value="form.type">
            <a-select-option value="info">通知</a-select-option>
            <a-select-option value="warning">警告</a-select-option>
            <a-select-option value="success">好消息</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="内容" required>
          <a-textarea v-model:value="form.content" placeholder="公告内容" :rows="6" />
        </a-form-item>
        <a-form-item label="置顶">
          <a-switch v-model:checked="form.pinned" />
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
const announcements = ref([])
const editVisible = ref(false)
const editingId = ref(null)

const form = reactive({
  title: '',
  content: '',
  type: 'info',
  pinned: false,
})

const columns = [
  { title: 'ID', dataIndex: 'id', key: 'id', width: 60 },
  { title: '标题', dataIndex: 'title', key: 'title' },
  { title: '类型', dataIndex: 'type', key: 'type', width: 80 },
  { title: '状态', key: 'status', width: 80 },
  { title: '置顶', dataIndex: 'pinned', key: 'pinned', width: 60 },
  { title: '发布时间', dataIndex: 'created_at', key: 'created_at', width: 180 },
  { title: '操作', key: 'action', width: 120 },
]

const fetchAnnouncements = async () => {
  loading.value = true
  try {
    const res = await api.get('/admin/announcements/')
    announcements.value = res.data.items || res.data
  } catch (e) {
    message.error('加载失败')
  } finally {
    loading.value = false
  }
}

const showEditModal = (record) => {
  if (record) {
    editingId.value = record.id
    Object.assign(form, record)
  } else {
    editingId.value = null
    form.title = ''
    form.content = ''
    form.type = 'info'
    form.pinned = false
  }
  editVisible.value = true
}

const saveAnnouncement = async () => {
  try {
    if (editingId.value) {
      await api.put(`/admin/announcements/${editingId.value}`, form)
    } else {
      await api.post('/admin/announcements/', form)
    }
    message.success('保存成功')
    editVisible.value = false
    fetchAnnouncements()
  } catch (e) {
    message.error('保存失败')
  }
}

const toggleStatus = async (record) => {
  const newStatus = record.status === 'published' ? 'draft' : 'published'
  try {
    await api.put(`/admin/announcements/${record.id}`, { status: newStatus })
    record.status = newStatus
    message.success('更新成功')
  } catch (e) {
    message.error('更新失败')
  }
}

const deleteAnnouncement = async (record) => {
  try {
    await api.delete(`/admin/announcements/${record.id}`)
    message.success('删除成功')
    fetchAnnouncements()
  } catch (e) {
    message.error('删除失败')
  }
}

onMounted(() => {
  fetchAnnouncements()
})
</script>
