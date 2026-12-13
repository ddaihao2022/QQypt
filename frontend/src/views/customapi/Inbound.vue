<template>
  <div>
    <PageHeader
      title="入站转发"
      subtitle="机器人收到消息时平台 POST 到你的接口；你返回什么，机器人就回什么"
    >
      <template #extra>
        <a-select
          v-model:value="botId"
          style="width: 240px"
          placeholder="选择机器人"
          :options="botOptions"
          @change="loadForwards"
        />
        <a-button type="primary" :disabled="!botId" @click="openCreate">
          <template #icon /><PlusOutlined /> 新增转发
        </a-button>
      </template>
    </PageHeader>

    <a-empty v-if="!botId" description="先选一个机器人" />
    <template v-else>
      <a-table
        :columns="columns"
        :data-source="forwards"
        :loading="loading"
        row-key="id"
        size="middle"
        :pagination="false"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'target'">
            <code>{{ record.target_url }}</code>
          </template>
          <template v-else-if="column.key === 'events'">
            <span v-if="!record.events || !record.events.length" class="muted">全部事件</span>
            <a-tag v-for="e in (record.events || []).slice(0, 4)" :key="e">{{ e }}</a-tag>
            <span v-if="(record.events || []).length > 4" class="muted">
              +{{ record.events.length - 4 }}
            </span>
          </template>
          <template v-else-if="column.key === 'enabled'">
            <a-switch
              :checked="record.enabled"
              size="small"
              @change="(v) => toggle(record, v)"
            />
          </template>
          <template v-else-if="column.key === 'stats'">
            <span class="ok">{{ record.success_count }}</span> /
            <span class="bad">{{ record.fail_count }}</span>
            <div class="muted">
              {{ record.last_forward_at ? formatTime(record.last_forward_at) : '从未转发' }}
            </div>
          </template>
          <template v-else-if="column.key === 'action'">
            <a-space>
              <a @click="testForward(record)">发测试请求</a>
              <a-popconfirm title="确认删除？" @confirm="remove(record)">
                <a class="danger">删除</a>
              </a-popconfirm>
            </a-space>
          </template>
        </template>
      </a-table>

      <a-card v-if="testResult" title="测试结果" size="small" style="margin-top: 16px">
        <a-alert
          :type="testResult.ok ? 'success' : 'error'"
          :message="testResult.ok ? '接口可访问' : '接口返回失败'"
          :description="`HTTP ${testResult.status_code}`"
          show-icon
        />
        <pre class="code">{{ testResult.body }}</pre>
      </a-card>

      <a-card title="平台会 POST 给你什么" size="small" style="margin-top: 24px">
        <pre class="code">{{ payloadSample }}</pre>
      </a-card>
    </template>

    <a-modal v-model:open="createOpen" title="新增入站转发" @ok="create" :confirm-loading="creating">
      <a-form layout="vertical">
        <a-form-item label="目标地址（你的 HTTPS 接口）" required>
          <a-input v-model:value="form.target_url" placeholder="https://your-server.com/hook" />
        </a-form-item>
        <a-form-item label="关心哪些事件（留空 = 全部）">
          <a-select
            v-model:value="form.events"
            mode="multiple"
            allow-clear
            placeholder="留空表示所有事件都转发"
            :options="eventOptions"
            :max-tag-count="3"
            show-search
            option-filter-prop="label"
          />
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="form.enabled">创建后立即启用</a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { formatServerTime } from '@/utils/time'
import { message } from 'ant-design-vue'
import { PlusOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { forwardsApi } from '@/api/forwards'
import { eventsApi } from '@/api/events'

const bots = ref([])
const botId = ref(null)
const forwards = ref([])
const loading = ref(false)
const creating = ref(false)
const createOpen = ref(false)
const testResult = ref(null)
const catalog = ref([])

const form = ref({ target_url: '', events: [], enabled: true })

const botOptions = computed(() =>
  bots.value.map((b) => ({ label: `${b.name || b.appid}（${b.appid}）`, value: b.id })),
)
const eventOptions = computed(() =>
  catalog.value.map((e) => ({ label: `${e.name} · ${e.type}`, value: e.type })),
)

const columns = [
  { title: '目标地址', key: 'target' },
  { title: '订阅事件', key: 'events', width: 300 },
  { title: '启用', key: 'enabled', width: 80 },
  { title: '成功 / 失败', key: 'stats', width: 160 },
  { title: '操作', key: 'action', width: 170 },
]

const payloadSample = `{
  "event_type": "GROUP_AT_MESSAGE_CREATE",
  "scene": "group",
  "content": "用户发的话（已去掉 @ 前缀）",
  "msg_id": "ROBOT1.0_xxx",
  "group_openid": "B2C3...",
  "user_openid": null,
  "channel_id": null,
  "author": "昵称",
  "bot_appid": "1020xxxx"
}`

const formatTime = (v) => formatServerTime(v)

const loadBots = async () => {
  try {
    const res = await botsApi.list({ limit: 100 })
    bots.value = res.data?.bots || []
    const saved = Number(localStorage.getItem('ypt.currentBotId') || 0)
    const hit = bots.value.find((b) => b.id === saved)
    botId.value = (hit || bots.value[0])?.id || null
    if (botId.value) await loadForwards()
  } catch (e) {
    /* ignore */
  }
}

const loadCatalog = async () => {
  try {
    const res = await eventsApi.catalog()
    catalog.value = res.data?.events || []
  } catch (e) {
    /* ignore */
  }
}

const loadForwards = async () => {
  if (!botId.value) return
  localStorage.setItem('ypt.currentBotId', String(botId.value))
  loading.value = true
  testResult.value = null
  try {
    const res = await forwardsApi.list(botId.value)
    forwards.value = res.data || []
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const openCreate = () => {
  form.value = { target_url: '', events: [], enabled: true }
  createOpen.value = true
}

const create = async () => {
  if (!form.value.target_url.startsWith('http')) {
    message.warning('目标地址要以 http(s):// 开头')
    return
  }
  creating.value = true
  try {
    await forwardsApi.create(botId.value, {
      target_url: form.value.target_url,
      events: form.value.events,
      enabled: form.value.enabled,
    })
    message.success('已添加')
    createOpen.value = false
    await loadForwards()
  } catch (e) {
    /* ignore */
  } finally {
    creating.value = false
  }
}

const toggle = async (record, enabled) => {
  try {
    await forwardsApi.update(record.id, {
      target_url: record.target_url,
      events: record.events || [],
      enabled,
    })
    await loadForwards()
  } catch (e) {
    /* ignore */
  }
}

const remove = async (record) => {
  try {
    await forwardsApi.remove(record.id)
    message.success('已删除')
    await loadForwards()
  } catch (e) {
    /* ignore */
  }
}

const testForward = async (record) => {
  try {
    const res = await forwardsApi.test(record.id)
    testResult.value = res.data
  } catch (e) {
    /* ignore */
  }
}

onMounted(() => {
  loadBots()
  loadCatalog()
})
</script>

<style scoped>
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.ok {
  color: #52c41a;
}
.bad {
  color: #ff4d4f;
}
.danger {
  color: #ff4d4f;
}
.code {
  background: var(--apple-bg);
  padding: 12px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  overflow-x: auto;
}
</style>
