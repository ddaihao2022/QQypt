<template>
  <div class="plugin-list">
    <a-card title="已安装插件" :bordered="false">
      <a-table :columns="columns" :data-source="installs" :loading="loading" row-key="id">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'enabled'">
            <a-switch v-model:checked="record.enabled" @change="toggleEnabled(record)" />
          </template>
          <template v-else-if="column.key === 'action'">
            <a-space>
              <a-button type="link" size="small" @click="configPlugin(record)">配置</a-button>
              <a-button type="link" size="small" danger @click="uninstall(record)">卸载</a-button>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>
    
    <a-modal v-model:open="configVisible" title="插件配置" @ok="saveConfig">
      <a-form :label-col="{ span: 4 }">
        <a-form-item label="插件">
          <span>{{ currentPlugin?.plugin?.name }}</span>
        </a-form-item>
        <a-form-item label="配置">
          <a-textarea v-model:value="configJson" :rows="6" placeholder="JSON 格式配置" />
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
const installs = ref([])
const configVisible = ref(false)
const currentPlugin = ref(null)
const configJson = ref('')

const columns = [
  { title: '插件名称', dataIndex: ['plugin', 'name'], key: 'name' },
  { title: '版本', dataIndex: 'installed_version', key: 'version' },
  { title: '安装时间', dataIndex: 'installed_at', key: 'installed_at' },
  { title: '启用', key: 'enabled' },
  { title: '操作', key: 'action' },
]

const fetchInstalls = async () => {
  loading.value = true
  try {
    const res = await api.get('/plugins/installed/')
    installs.value = res.data
  } catch (e) {
    message.error('加载失败')
  } finally {
    loading.value = false
  }
}

const toggleEnabled = async (record) => {
  try {
    await api.put(`/plugins/installed/${record.id}`, { enabled: record.enabled })
    message.success('更新成功')
  } catch (e) {
    record.enabled = !record.enabled
  }
}

const configPlugin = (record) => {
  currentPlugin.value = record
  configJson.value = JSON.stringify(record.config || {}, null, 2)
  configVisible.value = true
}

const saveConfig = async () => {
  try {
    const config = JSON.parse(configJson.value)
    await api.put(`/plugins/installed/${currentPlugin.value.id}`, { config })
    message.success('保存成功')
    configVisible.value = false
    fetchInstalls()
  } catch (e) {
    message.error('JSON 格式错误或保存失败')
  }
}

const uninstall = async (record) => {
  try {
    await api.delete(`/plugins/installed/${record.id}`)
    message.success('卸载成功')
    fetchInstalls()
  } catch (e) {
    message.error('卸载失败')
  }
}

onMounted(() => {
  fetchInstalls()
})
</script>
