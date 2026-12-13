<template>
  <div>
    <PageHeader
      title="插件审核"
      subtitle="通过后立刻上架到插件市场；展开任意一行可看 manifest 与配置表单 Schema"
    >
      <template #extra>
        <a-button @click="load" :loading="loading">刷新</a-button>
      </template>
    </PageHeader>

    <a-alert
      type="info"
      show-icon
      style="margin-bottom: 16px"
      message="拒绝时必须填原因"
      description="原因会展示给开发者，长度 1-500 字。"
    />

    <a-tabs v-model:activeKey="statusTab" class="tabs" @change="reloadFromFirst">
      <a-tab-pane key="reviewing" tab="待审核" />
      <a-tab-pane key="online" tab="已上架" />
      <a-tab-pane key="offline" tab="已下架" />
      <a-tab-pane key="rejected" tab="已拒绝" />
    </a-tabs>

    <a-table
      :columns="columns"
      :data-source="plugins"
      :loading="loading"
      row-key="id"
      size="middle"
      :pagination="pagination"
      :scroll="{ x: 1450 }"
      v-model:expandedRowKeys="expandedKeys"
      @expand="onExpand"
      @change="onTableChange"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'name'">
          <span class="name">{{ record.name || '未命名插件' }}</span>
          <a-tag v-if="record.official" size="small" color="blue">官方</a-tag>
        </template>

        <template v-else-if="column.key === 'slug'">
          <code class="slug">{{ record.slug || '-' }}</code>
        </template>

        <template v-else-if="column.key === 'runtime'">
          <a-tag :color="runtimeColor(record.runtime)">{{ record.runtime || '-' }}</a-tag>
        </template>

        <template v-else-if="column.key === 'install_count'">
          {{ record.install_count ?? 0 }}
        </template>

        <template v-else-if="column.key === 'status'">
          <a-tag :color="statusColor(record.status)">{{ statusLabel(record.status) }}</a-tag>
        </template>

        <template v-else-if="column.key === 'created_at'">
          {{ formatTime(record.created_at) }}
        </template>

        <template v-else-if="column.key === 'review'">
          <a-tooltip v-if="record.reject_reason" :title="record.reject_reason">
            <div class="reject ellipsis">{{ record.reject_reason }}</div>
          </a-tooltip>
          <span v-else class="muted">{{ record.reviewed_at ? formatTime(record.reviewed_at) : '—' }}</span>
        </template>

        <template v-else-if="column.key === 'action'">
          <a-space :size="8" wrap>
            <template v-if="record.status === 'reviewing'">
              <a-popconfirm
                title="通过后插件立刻在市场上架，确认？"
                ok-text="通过"
                @confirm="approve(record)"
              >
                <a>通过</a>
              </a-popconfirm>
              <a class="danger" @click="openReject(record)">拒绝</a>
            </template>
            <template v-else-if="record.status === 'online'">
              <a-popconfirm title="下架后市场里看不到它，已安装的机器人不受影响，确认？" @confirm="setStatus(record, 'offline')">
                <a class="danger">下架</a>
              </a-popconfirm>
            </template>
            <template v-else>
              <a-popconfirm title="重新上架到插件市场，确认？" @confirm="setStatus(record, 'online')">
                <a>上架</a>
              </a-popconfirm>
            </template>
          </a-space>
        </template>
      </template>

      <template #expandedRowRender="{ record }">
        <div class="expand">
          <a-spin :spinning="detailOf(record.id).loading">
            <a-empty
              v-if="detailOf(record.id).error && !detailOf(record.id).data"
              :description="detailOf(record.id).error"
            >
              <a-button size="small" @click="fetchDetail(record.id, true)">重试</a-button>
            </a-empty>

            <template v-else-if="detailOf(record.id).data">
              <a-descriptions :column="2" size="small" bordered>
                <a-descriptions-item label="描述" :span="2">
                  {{ detailOf(record.id).data.description || '-' }}
                </a-descriptions-item>
                <a-descriptions-item label="分类">
                  {{ detailOf(record.id).data.category || '-' }}
                </a-descriptions-item>
                <a-descriptions-item label="标签">
                  {{ detailOf(record.id).data.tags || '-' }}
                </a-descriptions-item>
                <a-descriptions-item label="入口">
                  {{ detailOf(record.id).data.entry || detailOf(record.id).data.endpoint || '-' }}
                </a-descriptions-item>
                <a-descriptions-item label="权限">
                  <a-tag v-for="perm in detailOf(record.id).data.permissions || []" :key="perm">
                    {{ perm }}
                  </a-tag>
                  <span v-if="!(detailOf(record.id).data.permissions || []).length" class="muted">无</span>
                </a-descriptions-item>
                <a-descriptions-item label="已安装机器人" :span="2">
                  <span v-if="(detailOf(record.id).data.installed_on || []).length">
                    {{ detailOf(record.id).data.installed_on.join(', ') }}
                  </span>
                  <span v-else class="muted">还没有机器人安装</span>
                </a-descriptions-item>
              </a-descriptions>

              <a-row :gutter="16" style="margin-top: 12px">
                <a-col :xs="24" :lg="12">
                  <div class="block-title">manifest.json</div>
                  <pre class="code">{{ pretty(detailOf(record.id).data.manifest) }}</pre>
                </a-col>
                <a-col :xs="24" :lg="12">
                  <div class="block-title">config_schema（安装后要填的项）</div>
                  <pre class="code">{{ pretty(detailOf(record.id).data.config_schema) }}</pre>
                </a-col>
              </a-row>
            </template>
          </a-spin>
        </div>
      </template>
    </a-table>

    <a-modal
      v-model:open="rejectOpen"
      title="拒绝这个插件"
      :confirm-loading="rejecting"
      ok-text="确认拒绝"
      :ok-button-props="{ danger: true }"
      @ok="submitReject"
    >
      <p>
        插件：<strong>{{ rejectingPlugin?.name || '-' }}</strong>
        <span class="muted">（{{ rejectingPlugin?.slug || rejectingPlugin?.id }}）</span>
      </p>
      <a-textarea
        v-model:value="rejectReason"
        placeholder="写清楚问题，开发者会看到这段原因（1-500 字）"
        :rows="4"
        :maxlength="500"
        show-word-limit
      />
      <div class="muted" style="margin-top: 8px">原因不能为空，也不能超过 500 字。</div>
    </a-modal>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { message } from 'ant-design-vue'
import dayjs from 'dayjs'
import PageHeader from '@/components/PageHeader.vue'
import { adminApi } from '@/api/admin'
import { pluginsApi } from '@/api/plugins'

const loading = ref(false)
const statusTab = ref('reviewing')
const plugins = ref([])

const expandedKeys = ref([])
const detailCache = reactive({})

const rejectOpen = ref(false)
const rejecting = ref(false)
const rejectingPlugin = ref(null)
const rejectReason = ref('')

const pagination = reactive({
  current: 1,
  pageSize: 20,
  total: 0,
  showSizeChanger: true,
  pageSizeOptions: ['10', '20', '50', '100'],
  showTotal: (t) => `共 ${t} 条`,
})

const columns = [
  { title: 'ID', dataIndex: 'id', key: 'id', width: 70 },
  { title: '名称', key: 'name', width: 190 },
  { title: '标识', key: 'slug', width: 160 },
  { title: '作者', dataIndex: 'author', key: 'author', width: 120, ellipsis: true },
  { title: '版本', dataIndex: 'version', key: 'version', width: 90 },
  { title: '运行时', key: 'runtime', width: 100 },
  { title: '装机量', key: 'install_count', width: 90, align: 'center' },
  { title: '状态', key: 'status', width: 100 },
  { title: '提交时间', key: 'created_at', width: 160 },
  { title: '审核信息', key: 'review', width: 200 },
  { title: '操作', key: 'action', width: 130, fixed: 'right' },
]

const STATUS_LABEL = { reviewing: '待审核', online: '已上架', offline: '已下架', rejected: '已拒绝' }
const STATUS_COLOR = { reviewing: 'orange', online: 'green', offline: 'default', rejected: 'red' }
const statusLabel = (s) => STATUS_LABEL[s] || s || '-'
const statusColor = (s) => STATUS_COLOR[s] || 'default'
const runtimeColor = (r) => ({ process: 'blue', http: 'green', container: 'purple' }[r] || 'default')

const formatTime = (v) => (v ? dayjs(v).format('YYYY-MM-DD HH:mm') : '-')
const pretty = (v) => JSON.stringify(v || {}, null, 2)

// 拦截器已统一提示后端 detail，这里只兜网络异常/无响应
const fallback = (e) => {
  if (!e?.response) message.error('网络异常，请检查连接后重试')
}

const load = async () => {
  loading.value = true
  try {
    const res = await adminApi.listPlugins({
      status: statusTab.value || undefined,
      skip: (pagination.current - 1) * pagination.pageSize,
      limit: pagination.pageSize,
    })
    const data = res.data || {}
    plugins.value = Array.isArray(data.items) ? data.items : []
    pagination.total = data.total ?? plugins.value.length
    if (!plugins.value.length && pagination.current > 1 && pagination.total > 0) {
      pagination.current = 1
      await load()
    }
  } catch (e) {
    fallback(e)
  } finally {
    loading.value = false
  }
}

const reloadFromFirst = () => {
  pagination.current = 1
  expandedKeys.value = []
  load()
}

const onTableChange = (pag) => {
  pagination.current = pag?.current || 1
  pagination.pageSize = pag?.pageSize || 20
  load()
}

// 列表接口不返回 manifest，展开时才按 id 拉一次详情，结果缓存在 detailCache
const detailOf = (id) => detailCache[id] || { loading: false, data: null, error: '' }

const fetchDetail = async (id, force = false) => {
  const cached = detailCache[id]
  if (!force && cached && (cached.data || cached.loading)) return
  detailCache[id] = { loading: true, data: cached?.data || null, error: '' }
  try {
    const res = await pluginsApi.detail(id)
    detailCache[id] = { loading: false, data: res.data || {}, error: '' }
  } catch (e) {
    fallback(e)
    detailCache[id] = {
      loading: false,
      data: null,
      error: e?.response?.data?.detail || '详情加载失败',
    }
  }
}

// 展开某行时按 id 拉一次 manifest（列表接口不返回详情）
const onExpand = (expanded, record) => {
  if (expanded) fetchDetail(record.id)
}

const afterAction = async (id) => {
  // 状态变了，缓存的详情作废
  delete detailCache[id]
  expandedKeys.value = expandedKeys.value.filter((k) => k !== id)
  await load()
}

const approve = async (record) => {
  try {
    await adminApi.approvePlugin(record.id)
    message.success(`「${record.name || record.id}」已通过并上架`)
    await afterAction(record.id)
  } catch (e) {
    fallback(e)
  }
}

const setStatus = async (record, status) => {
  try {
    await adminApi.updatePlugin(record.id, { status })
    message.success(status === 'online' ? '已上架' : '已下架')
    await afterAction(record.id)
  } catch (e) {
    fallback(e)
  }
}

const openReject = (record) => {
  rejectingPlugin.value = record
  rejectReason.value = ''
  rejectOpen.value = true
}

const submitReject = async () => {
  const reason = rejectReason.value.trim()
  if (!reason) {
    message.warning('请填写拒绝原因（后端要求必填）')
    return
  }
  if (reason.length > 500) {
    message.warning('拒绝原因最多 500 字')
    return
  }
  rejecting.value = true
  try {
    await adminApi.rejectPlugin(rejectingPlugin.value.id, reason)
    message.success('已拒绝，原因已记录')
    rejectOpen.value = false
    await afterAction(rejectingPlugin.value.id)
    rejectingPlugin.value = null
  } catch (e) {
    fallback(e)
  } finally {
    rejecting.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.tabs :deep(.ant-tabs-nav) {
  margin-bottom: 12px;
}
.name {
  font-weight: 500;
  margin-right: 6px;
}
.slug {
  font-size: 12px;
  background: var(--apple-bg);
  padding: 2px 6px;
  border-radius: 4px;
}
.reject {
  color: #cf1322;
  font-size: 12px;
}
.ellipsis {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.expand {
  padding: 4px 8px 8px;
}
.block-title {
  font-size: 12px;
  color: var(--apple-text-tertiary);
  margin-bottom: 6px;
}
.code {
  background: var(--apple-bg);
  padding: 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  max-height: 260px;
  overflow: auto;
  margin: 0;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.danger {
  color: #ff4d4f;
}
</style>
