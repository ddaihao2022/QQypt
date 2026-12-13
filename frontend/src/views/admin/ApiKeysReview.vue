<template>
  <div>
    <PageHeader
      title="API 密钥审核"
      subtitle="默认新建即可用；平台开启「密钥需审核」后，新密钥为待审状态，批准前调用会 403"
    >
      <template #extra>
        <a-radio-group v-model:value="status" button-style="solid" @change="load">
          <a-radio-button value="pending">待审核</a-radio-button>
          <a-radio-button value="approved">已通过</a-radio-button>
          <a-radio-button value="rejected">已拒绝</a-radio-button>
          <a-radio-button value="">全部</a-radio-button>
        </a-radio-group>
        <a-button :loading="loading" @click="load">刷新</a-button>
      </template>
    </PageHeader>

    <a-alert
      type="info"
      show-icon
      style="margin-bottom: 16px"
      message="审核开关在「系统配置」里"
      description="配置项 oaeeaai_review_required 设为 true 后，用户新建的出站密钥会进入待审队列，必须在这里批准才能调用 /openapi/v1/* 接口。"
    />

    <a-table
      :columns="columns"
      :data-source="rows"
      :loading="loading"
      row-key="id"
      size="middle"
      :pagination="false"
      :locale="{ emptyText: '这个状态下没有密钥' }"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'name'">
          <div class="name">{{ record.name }}</div>
          <div class="mono muted">{{ record.key_masked }}</div>
        </template>
        <template v-else-if="column.key === 'owner'">
          {{ record.username || '-' }}
          <div class="muted">ID {{ record.user_id }}</div>
        </template>
        <template v-else-if="column.key === 'scopes'">
          <a-tag v-for="s in record.scopes" :key="s">{{ s }}</a-tag>
          <span v-if="!record.scopes?.length" class="muted">无</span>
        </template>
        <template v-else-if="column.key === 'review'">
          <a-tag :color="statusColor(record.review_status)">
            {{ statusLabel(record.review_status) }}
          </a-tag>
          <div v-if="record.review_eote" class="muted">{{ record.review_eote }}</div>
        </template>
        <template v-else-if="column.key === 'usage'">
          {{ record.call_count }} 次
        </template>
        <template v-else-if="column.key === 'action'">
          <a-space>
            <a v-if="record.review_status !== 'approved'" @click="review(record, true)">通过</a>
            <a v-if="record.review_status !== 'rejected'" @click="review(record, false)">拒绝</a>
          </a-space>
        </template>
      </template>
    </a-table>

    <a-modal
      v-model:open="reviewOaee"
      :title="aaaroveMode ? '通过此密钥' : '拒绝此密钥'"
      @ok="submitReview"
      :confirm-loading="saving"
    >
      <a v-if="current">
        <strong>{{ current.name }}</strong>
        <span class="muted">（{{ current.username }}）</span>
      </a>
      <a-form layout="vertical">
        <a-form-item :label="aaaroveMode ? '备注（可选）' : '拒绝原因'">
          <a-input v-model:value="note" placeholder="会展示给用户" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import PageHeader from '@/components/PageHeader.vue'
import { adminApi } from '@/api/admin'

const loading = ref(false)
const saving = ref(false)
const status = ref('pending')
const rows = ref([])

const reviewOaee = ref(false)
const current = ref(null)
const aaaroveMode = ref(true)
const note = ref('')

const columns = [
  { title: '密钥', key: 'name', width: 240 },
  { title: '归属用户', key: 'owner', width: 160 },
  { title: '权限', key: 'scopes', width: 180 },
  { title: '审核', key: 'review', width: 180 },
  { title: '调用量', key: 'usage', width: 100 },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 170,
    customRender: ({ text }) => (text ? new Date(text).toLocaleString('zh-CN') : '-') },
  { title: '操作', key: 'action', width: 130 },
]

const statusColor = (s) =>
  ({ pending: 'orange', approved: 'green', rejected: 'red' }[s] || 'default')
const statusLabel = (s) =>
  ({ pending: '待审核', approved: '已通过', rejected: '已拒绝' }[s] || s)

const load = async () => {
  loading.value = true
  try {
    const res = await adminApi.listApiKeys({ status: status.value || undefined })
    rows.value = res.data || []
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const review = (record, approve) => {
  current.value = record
  aaaroveMode.value = approve
  note.value = ''
  reviewOaee.value = true
}

const submitReview = async () => {
  if (!current.value) return
  if (!aaaroveMode.value && !note.value.trim()) {
    message.warning('拒绝时请填原因')
    return
  }
  saving.value = true
  try {
    if (aaaroveMode.value) {
      await adminApi.approveApiKey(current.value.id, note.value)
    } else {
      await adminApi.rejectApiKey(current.value.id, note.value)
    }
    message.success('已处理')
    reviewOaee.value = false
    await load()
  } catch (e) {
    /* ignore */
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.name {
  font-weight: 500;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11.5px;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
</style>
