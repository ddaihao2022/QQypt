<template>
  <div>
    <PageHeader title="更新日志" subtitle="给用户看的版本记录，会展示在 /insights/updates 这个公开接口上">
      <template #extra>
        <a-button type="primary" @click="openCreate">
          <PlusOutlined /> 发布更新
        </a-button>
        <a-button :loading="loading" @click="load">刷新</a-button>
      </template>
    </PageHeader>

    <a-empty v-if="!rows.length && !loading" description="还没有发布过更新日志" />

    <a-timeline v-else style="margin-top: 8px">
      <a-timeline-item v-for="r in rows" :key="r.id">
        <template #color>
          <span class="dot" />
        </template>
        <div class="item">
          <div class="head">
            <a-space>
              <a-tag color="blue">v{{ r.version }}</a-tag>
              <strong>{{ r.title }}</strong>
              <span class="muted">{{ formatTime(r.created_at) }}</span>
            </a-space>
            <a-popconfirm title="确认删除？" @confirm="remove(r)">
              <a class="danger">删除</a>
            </a-popconfirm>
          </div>
          <div class="content">{{ r.content }}</div>
        </div>
      </a-timeline-item>
    </a-timeline>

    <a-modal v-model:open="createOpen" title="发布更新日志" @ok="create" :confirm-loading="saving">
      <a-form layout="vertical">
        <a-form-item label="版本号" required>
          <a-input v-model:value="form.version" placeholder="例如 2.1.0" />
        </a-form-item>
        <a-form-item label="标题" required>
          <a-input v-model:value="form.title" placeholder="这次更新一句话概括" />
        </a-form-item>
        <a-form-item label="内容" required>
          <a-textarea v-model:value="form.content" :rows="6" placeholder="支持多行" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { formatServerTime } from '@/utils/time'
import { message } from 'ant-design-vue'
import { PlusOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { insightsApi } from '@/api/insights'

const loading = ref(false)
const saving = ref(false)
const rows = ref([])
const createOpen = ref(false)
const form = ref({ version: '', title: '', content: '' })

const formatTime = (v) => formatServerTime(v)

const load = async () => {
  loading.value = true
  try {
    const res = await insightsApi.updateLogs({ limit: 100 })
    rows.value = res.data || []
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const openCreate = () => {
  form.value = { version: '', title: '', content: '' }
  createOpen.value = true
}

const create = async () => {
  if (!form.value.version.trim() || !form.value.title.trim() || !form.value.content.trim()) {
    message.warning('版本号、标题、内容都要填')
    return
  }
  saving.value = true
  try {
    await insightsApi.createUpdateLog({
      version: form.value.version.trim(),
      title: form.value.title.trim(),
      content: form.value.content,
    })
    message.success('已发布')
    createOpen.value = false
    await load()
  } catch (e) {
    /* ignore */
  } finally {
    saving.value = false
  }
}

const remove = async (row) => {
  try {
    await insightsApi.removeUpdateLog(row.id)
    message.success('已删除')
    await load()
  } catch (e) {
    /* ignore */
  }
}

onMounted(load)
</script>

<style scoped>
.item {
  background: var(--apple-surface);
  border: 1px solid var(--apple-border);
  border-radius: 12px;
  padding: 12px 14px;
  box-shadow: var(--apple-shadow-card);
}
.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 6px;
}
.content {
  white-space: pre-wrap;
  color: var(--apple-text-secondary);
  font-size: 13px;
  line-height: 1.7;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.danger {
  color: #ff4d4f;
}
.dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--apple-blue);
}
</style>
