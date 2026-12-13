<template>
  <div>
    <PageHeader
      title="系统配置"
      subtitle="站点基础信息、开放注册开关与公告管理"
    />

    <a-row :gutter="16">
      <a-col :xs="24" :lg="10">
        <a-card size="small" title="站点配置">
          <a-form layout="vertical" :model="config">
            <a-form-item label="站点名称">
              <a-input v-model:value="config.site_name" placeholder="显示在页面标题" />
            </a-form-item>
            <a-form-item label="备案号">
              <a-input v-model:value="config.icp_number" placeholder="如 京ICP备xxxxxxxx号" />
            </a-form-item>
            <a-form-item label="开放注册">
              <a-switch v-model:checked="config.allow_register" />
              <span class="muted" style="margin-left: 8px">关闭后新用户无法自助注册</span>
            </a-form-item>

            <a-divider style="margin: 8px 0 16px">收款 · 易支付</a-divider>

            <a-form-item label="网关地址">
              <a-input
                v-model:value="config.yipay_gateway"
                placeholder="https://pay.example.com（填商户后台的站，不要带 /submit.php）"
              />
            </a-form-item>
            <a-form-item label="商户 PID">
              <a-input v-model:value="config.yipay_pid" placeholder="易支付后台的商户 ID" />
            </a-form-item>
            <a-form-item label="商户密钥">
              <a-input-password
                v-model:value="config.yipay_key"
                :placeholder="
                  config.yipay_key_masked
                    ? `已配置（${config.yipay_key_masked}），留空表示不修改`
                    : '易支付后台的商户密钥，用于 MD5 签名'
                "
              />
            </a-form-item>
            <a-form-item label="默认通道">
              <a-select v-model:value="config.yipay_channel">
                <a-select-option value="alipay">支付宝</a-select-option>
                <a-select-option value="wxpay">微信支付</a-select-option>
                <a-select-option value="qqpay">QQ 钱包</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="支付完成跳回">
              <a-input
                v-model:value="config.yipay_return_url"
                placeholder="留空则用 PUBLIC_BASE_URL + /api/v1/pay/yipay/return"
              />
            </a-form-item>
            <p class="muted" style="margin-bottom: 12px">
              回调地址（填到易支付后台）：<code>{{ notifyUrl }}</code>
            </p>

            <a-button type="primary" :loading="saving" @click="save">保存配置</a-button>
          </a-form>
        </a-card>
      </a-col>

      <a-col :xs="24" :lg="14">
        <a-card size="small" title="公告管理">
          <template #extra>
            <a-button size="small" type="primary" @click="openCreate">新建公告</a-button>
          </template>

          <a-table
            :columns="columns"
            :data-source="announcements"
            row-key="id"
            size="small"
            :pagination="false"
            :loading="loadingAnn"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'title'">
                <div class="title">{{ record.title }}</div>
                <div class="muted">{{ record.content }}</div>
              </template>
              <template v-else-if="column.key === 'enabled'">
                <a-badge
                  :status="record.enabled ? 'success' : 'default'"
                  :text="record.enabled ? '启用' : '停用'"
                />
              </template>
              <template v-else-if="column.key === 'time'">
                {{ formatTime(record.created_at) }}
              </template>
              <template v-else-if="column.key === 'action'">
                <a-popconfirm title="确认删除？" @confirm="remove(record)">
                  <a class="danger">删除</a>
                </a-popconfirm>
              </template>
            </template>
          </a-table>
        </a-card>
      </a-col>
    </a-row>

    <a-modal v-model:open="createOpen" title="新建公告" @ok="create" :confirm-loading="creating">
      <a-form layout="vertical">
        <a-form-item label="标题" required>
          <a-input v-model:value="form.title" />
        </a-form-item>
        <a-form-item label="内容" required>
          <a-textarea v-model:value="form.content" :rows="4" />
        </a-form-item>
        <a-form-item label="优先级（数值越大越靠前）">
          <a-input-number v-model:value="form.priority" style="width: 100%" />
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="form.enabled">立即启用</a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { formatServerTime } from '@/utils/time'
import { message } from 'ant-design-vue'
import PageHeader from '@/components/PageHeader.vue'
import { adminApi } from '@/api/admin'

const config = ref({
  site_name: '',
  icp_number: '',
  allow_register: true,
  yipay_gateway: '',
  yipay_pid: '',
  yipay_key: '',
  yipay_key_masked: '',
  yipay_channel: 'alipay',
  yipay_return_url: '',
})
const saving = ref(false)

// 回调地址是「填到易支付后台」的那个；用当前站点地址拼出来给管理员复制
const notifyUrl = computed(() => {
  const base = window.location.origin.replace(':3000', ':8000').replace(':5173', ':8000')
  return `${base}/api/v1/pay/yipay/notify`
})

const announcements = ref([])
const loadingAnn = ref(false)
const creating = ref(false)
const createOpen = ref(false)
const form = ref({ title: '', content: '', priority: 0, enabled: true })

const columns = [
  { title: '公告', key: 'title' },
  { title: '状态', key: 'enabled', width: 100 },
  { title: '时间', key: 'time', width: 170 },
  { title: '操作', key: 'action', width: 80 },
]

const formatTime = (v) => formatServerTime(v)

const loadConfig = async () => {
  try {
    const res = await adminApi.getConfig()
    config.value = { ...config.value, ...res.data }
  } catch (e) {
    /* ignore */
  }
}

const save = async () => {
  saving.value = true
  try {
    const payload = {
      site_name: config.value.site_name,
      icp_number: config.value.icp_number,
      allow_register: config.value.allow_register,
      yipay_gateway: config.value.yipay_gateway || '',
      yipay_pid: config.value.yipay_pid || '',
      yipay_channel: config.value.yipay_channel || 'alipay',
      yipay_return_url: config.value.yipay_return_url || '',
    }
    // 密钥留空表示「不改」：不能把打码值写回去
    if (config.value.yipay_key) payload.yipay_key = config.value.yipay_key
    await adminApi.updateConfig(payload)
    message.success('已保存')
    await loadConfig()
  } catch (e) {
    /* ignore */
  } finally {
    saving.value = false
  }
}

const loadAnnouncements = async () => {
  loadingAnn.value = true
  try {
    const res = await adminApi.listAnnouncements({ limit: 50 })
    announcements.value = res.data || []
  } catch (e) {
    /* ignore */
  } finally {
    loadingAnn.value = false
  }
}

const openCreate = () => {
  form.value = { title: '', content: '', priority: 0, enabled: true }
  createOpen.value = true
}

const create = async () => {
  if (!form.value.title.trim() || !form.value.content.trim()) {
    message.warning('标题和内容都要填')
    return
  }
  creating.value = true
  try {
    await adminApi.createAnnouncement(form.value)
    message.success('已创建')
    createOpen.value = false
    await loadAnnouncements()
  } catch (e) {
    /* ignore */
  } finally {
    creating.value = false
  }
}

const remove = async (record) => {
  try {
    await adminApi.removeAnnouncement(record.id)
    message.success('已删除')
    await loadAnnouncements()
  } catch (e) {
    /* ignore */
  }
}

onMounted(() => {
  loadConfig()
  loadAnnouncements()
})
</script>

<style scoped>
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.title {
  font-weight: 500;
}
.danger {
  color: #ff4d4f;
}
</style>
