<template>
  <div>
    <PageHeader
      title="用户管理"
      subtitle="改角色、启停、删除全部即时生效；删用户会连带删掉他的机器人、事件与插件安装"
    >
      <template #extra>
        <a-input-search
          v-model:value="query"
          placeholder="按用户名模糊搜索"
          style="width: 200px"
          allow-clear
          @search="reloadFromFirst"
        />
        <a-select
          v-model:value="roleFilter"
          style="width: 130px"
          :options="roleFilterOptions"
          @change="reloadFromFirst"
        />
        <a-button @click="load" :loading="loading">刷新</a-button>
        <span class="muted">共 {{ pagination.total }} 个用户</span>
      </template>
    </PageHeader>

    <a-alert
      type="info"
      show-icon
      style="margin-bottom: 16px"
      message="被拒的操作会原样返回原因"
      description="后端会拒绝「取消自己的管理员权限」和「禁用自己的账号」，被拒时把原因原样显示出来。"
    />

    <a-table
      :columns="columns"
      :data-source="users"
      :loading="loading"
      row-key="id"
      size="middle"
      :pagination="pagination"
      :scroll="{ x: 1150 }"
      @change="onTableChange"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'username'">
          <span class="name">{{ record.username }}</span>
          <a-tag v-if="isSelf(record)" size="small" color="gold">本人</a-tag>
        </template>

        <template v-else-if="column.key === 'role'">
          <a-tag :color="roleColor(record.role)">{{ roleLabel(record.role) }}</a-tag>
        </template>

        <template v-else-if="column.key === 'balance'">
          ¥{{ money(record.balance) }}
        </template>

        <template v-else-if="column.key === 'bot_count'">
          {{ record.bot_count ?? 0 }}
        </template>

        <template v-else-if="column.key === 'is_active'">
          <a-switch
            :checked="!!record.is_active"
            :loading="submitting === record.id"
            checked-children="启用"
            un-checked-children="禁用"
            @change="(checked) => toggleActive(record, checked)"
          />
        </template>

        <template v-else-if="column.key === 'created_at'">
          {{ formatTime(record.created_at) }}
        </template>

        <template v-else-if="column.key === 'action'">
          <a-space :size="8" wrap>
            <a-select
              :value="record.role || 'user'"
              size="small"
              style="width: 96px"
              :options="roleOptions"
              :disabled="submitting === record.id"
              @change="(role) => changeRole(record, role)"
            />
            <a-popconfirm
              title="删除后该用户及其机器人、插件安装会一起消失，确认？"
              ok-text="删除"
              :ok-button-props="{ danger: true }"
              @confirm="remove(record)"
            >
              <a class="danger">删除</a>
            </a-popconfirm>
            <a v-if="record.is_active" class="warn" @click="openBan(record)">封禁</a>
            <a v-else class="ok" @click="unban(record)">解封</a>
          </a-space>
        </template>
      </template>
    </a-table>

    <a-modal
      v-model:open="banOpen"
      title="封禁用户"
      @ok="submitBan"
      :confirm-loading="banning"
      ok-text="确认封禁"
    >
      <p v-if="banTarget">
        将封禁 <strong>{{ banTarget.username }}</strong>，该账号会立刻无法登录。
      </p>
      <a-form layout="vertical">
        <a-form-item label="封禁原因" required>
          <a-input v-model:value="banForm.reason" placeholder="用户登录时会看到这句话" />
        </a-form-item>
        <a-form-item label="封禁时长">
          <a-input-number v-model:value="banForm.days" :min="0" :max="3650" style="width: 160px" />
          <span class="muted" style="margin-left: 8px">天，0 表示永久</span>
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { message } from 'ant-design-vue'
import dayjs from 'dayjs'
import PageHeader from '@/components/PageHeader.vue'
import { adminApi } from '@/api/admin'
import { useAuthStore } from '@/stores/auth'

const authStore = useAuthStore()

const loading = ref(false)
const submitting = ref(null)

const users = ref([])
const query = ref('')
const roleFilter = ref('')

const pagination = reactive({
  current: 1,
  pageSize: 20,
  total: 0,
  showSizeChanger: true,
  pageSizeOptions: ['10', '20', '50', '100'],
  showTotal: (t) => `共 ${t} 条`,
})

const roleOptions = [
  { label: '普通用户', value: 'user' },
  { label: '代理', value: 'agent' },
  { label: '管理员', value: 'admin' },
]

const roleFilterOptions = [{ label: '全部角色', value: '' }, ...roleOptions]

const columns = [
  { title: 'ID', dataIndex: 'id', key: 'id', width: 70 },
  { title: '用户名', key: 'username', width: 180 },
  { title: '邮箱', dataIndex: 'email', key: 'email', width: 200, ellipsis: true },
  { title: '角色', key: 'role', width: 90 },
  { title: '余额', key: 'balance', width: 100, align: 'right' },
  { title: '机器人数量', key: 'bot_count', width: 100, align: 'center' },
  { title: '状态', key: 'is_active', width: 110 },
  { title: '注册时间', key: 'created_at', width: 160 },
  { title: '操作', key: 'action', width: 190, fixed: 'right' },
]

const ROLE_LABEL = { admin: '管理员', agent: '代理', user: '普通用户' }
const roleLabel = (role) => ROLE_LABEL[role] || role || '普通用户'
const roleColor = (role) => ({ admin: 'red', agent: 'blue' }[role] || 'default')

const money = (v) => Number(v || 0).toFixed(2)
const formatTime = (v) => (v ? dayjs(v).format('YYYY-MM-DD HH:mm') : '-')
const isSelf = (record) => !!authStore.user?.id && authStore.user.id === record.id

// 拦截器已统一提示后端 detail，这里只兜网络异常/无响应
const fallback = (e) => {
  if (!e?.response) message.error('网络异常，请检查连接后重试')
}

const load = async () => {
  loading.value = true
  try {
    const res = await adminApi.listUsers({
      q: query.value.trim() || undefined,
      role: roleFilter.value || undefined,
      skip: (pagination.current - 1) * pagination.pageSize,
      limit: pagination.pageSize,
    })
    const data = res.data || {}
    users.value = Array.isArray(data.items) ? data.items : []
    pagination.total = data.total ?? users.value.length
    // 删到空页时回退一页
    if (!users.value.length && pagination.current > 1 && pagination.total > 0) {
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
  load()
}

const onTableChange = (pag) => {
  pagination.current = pag?.current || 1
  pagination.pageSize = pag?.pageSize || 20
  load()
}

const changeRole = async (record, role) => {
  if (!role || role === record.role) return
  submitting.value = record.id
  try {
    await adminApi.updateUser(record.id, { role })
    message.success(`已把「${record.username || record.id}」设为${roleLabel(role)}`)
    await load()
  } catch (e) {
    fallback(e)
    await load()
  } finally {
    submitting.value = null
  }
}

const toggleActive = async (record, checked) => {
  submitting.value = record.id
  try {
    await adminApi.updateUser(record.id, { is_active: checked })
    record.is_active = checked
    message.success(checked ? `已启用「${record.username || record.id}」` : `已禁用「${record.username || record.id}」`)
  } catch (e) {
    fallback(e)
    await load()
  } finally {
    submitting.value = null
  }
}

const remove = async (record) => {
  submitting.value = record.id
  try {
    await adminApi.removeUser(record.id)
    message.success('已删除')
    await load()
  } catch (e) {
    fallback(e)
  } finally {
    submitting.value = null
  }
}

// ===== 封禁 =====
const banOpen = ref(false)
const banTarget = ref(null)
const banning = ref(false)
const banForm = ref({ reason: '', days: 0 })

const openBan = (record) => {
  banTarget.value = record
  banForm.value = { reason: '', days: 0 }
  banOpen.value = true
}

const submitBan = async () => {
  if (!banForm.value.reason.trim()) {
    message.warning('请填封禁原因，用户登录时会看到')
    return
  }
  banning.value = true
  try {
    await adminApi.banUser(banTarget.value.id, {
      reason: banForm.value.reason.trim(),
      days: banForm.value.days || 0,
    })
    message.success('已封禁')
    banOpen.value = false
    await load()
  } catch (e) {
    fallback(e)
  } finally {
    banning.value = false
  }
}

const unban = async (record) => {
  try {
    await adminApi.unbanUser(record.id)
    message.success('已解封')
    await load()
  } catch (e) {
    fallback(e)
  }
}

onMounted(load)
</script>

<style scoped>
.name {
  font-weight: 500;
  margin-right: 4px;
}
.warn {
  color: #ff9f0a;
}
.ok {
  color: #30d158;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.danger {
  color: #ff4d4f;
}
</style>
