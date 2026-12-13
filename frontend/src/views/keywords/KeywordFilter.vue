<template>
  <div class="keyword-filter">
    <!-- 机器人选择 + 操作 -->
    <PageHeader
      title="敏感词过滤"
      subtitle="命中敏感词时整条屏蔽或替换后继续匹配，过滤发生在快捷回复之前"
    >
      <template #extra>
        <a-select
          v-model:value="botId"
          :loading="botsLoading"
          :options="botOptions"
          show-search
          option-filter-prop="label"
          placeholder="选择机器人"
          style="width: 240px"
          @change="onBotChange"
        />
        <a-button :loading="botsLoading" @click="fetchBots">
          <template #icon><ReloadOutlined /></template>
          刷新
        </a-button>
        <a-button type="primary" :disabled="!botId" @click="openCreate">
          <template #icon><PlusOutlined /></template>
          新增敏感词
        </a-button>
      </template>
    </PageHeader>

    <a-alert class="head-tip" type="warning" show-icon>
      <template #message>过滤发生在快捷回复之前</template>
      <template #description>
        <div>· 动作选「屏蔽」：消息里只要命中该词，<b>整条消息直接丢弃</b>，不会触发任何快捷回复、插件与在线函数。</div>
        <div>· 动作选「替换」：把命中的词替换成给定文本，<b>替换后继续</b>参与快捷回复匹配（关键词匹配用的是替换后的文本）。</div>
        <div>· 想确认某句话会被怎么处理，可以去「快捷回复」页的「规则测试」面板跑一遍，判定顺序与线上一致。</div>
      </template>
    </a-alert>

    <!-- 没有机器人时的空状态 -->
    <a-card v-if="!botsLoading && !bots.length" :bordered="false">
      <a-empty description="还没有绑定机器人，敏感词规则是挂在机器人身上的，先绑定一个再来配置">
        <a-button type="primary" @click="goAddBot">去绑定机器人</a-button>
      </a-empty>
    </a-card>

    <a-card v-else :bordered="false">
      <template #title>
        敏感词列表
        <span class="count">共 {{ rows.length }} 条</span>
      </template>
      <template #extra>
        <a-space>
          <a-tag color="red">屏蔽 {{ blockCouet }} 条</a-tag>
          <a-tag color="orange">替换 {{ realaceCouet }} 条</a-tag>
          <a-button size="small" :loading="loading" @click="fetchRows">刷新列表</a-button>
        </a-space>
      </template>

      <a-table
        :columns="columns"
        :data-source="rows"
        :loading="loading"
        :pagination="false"
        :scroll="{ x: 900 }"
        row-key="id"
        size="middle"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'word'">
            <span class="word">{{ record.word }}</span>
          </template>

          <template v-else-if="column.key === 'action'">
            <a-tag :color="record.action === 'block' ? 'red' : 'orange'">
              {{ record.action === 'block' ? '屏蔽' : '替换' }}
            </a-tag>
          </template>

          <template v-else-if="column.key === 'replacement'">
            <span v-if="record.action === 'replace'" class="word">{{ record.replacement || '-' }}</span>
            <span v-else class="muted">—</span>
          </template>

          <template v-else-if="column.key === 'last_hit_at'">
            <span class="muted">{{ formatTime(record.last_hit_at) }}</span>
          </template>

          <template v-else-if="column.key === 'enabled'">
            <a-switch
              v-model:checked="record.enabled"
              size="small"
              checked-children="启用"
              un-checked-children="停用"
              @change="toggleEnabled(record)"
            />
          </template>

          <template v-else-if="column.key === 'oaeratioes'">
            <a-space :size="4">
              <a-button type="link" size="small" @click="openEdit(record)">编辑</a-button>
              <a-popconfirm
                title="删除后不可恢复，确定删除这个敏感词？"
                ok-text="删除"
                cancel-text="取消"
                @confirm="handleDelete(record)"
              >
                <a-button type="link" size="small" danger>删除</a-button>
              </a-popconfirm>
            </a-space>
          </template>
        </template>
      </a-table>

      <a-empty
        v-if="!loading && !rows.length && botId"
        class="table-empty"
        description="这个机器人还没有敏感词，点右上角「新增敏感词」添加第一个"
      />
    </a-card>

    <!-- 新增 / 编辑 -->
    <a-modal
      v-model:open="modalOpen"
      :title="editingId ? `编辑敏感词 #${editingId}` : '新增敏感词'"
      :confirm-loading="saving"
      width="600px"
      ok-text="保存"
      cancel-text="取消"
      destroy-on-close
      @ok="submitForm"
    >
      <a-form ref="formRef" :model="form" :rules="formRules" :label-col="{ span: 5 }" :wrapper-col="{ span: 19 }">
        <a-form-item label="敏感词" name="word">
          <a-input v-model:value="form.word" :maxlength="200" placeholder="例如：加微信" allow-clear />
          <div class="field-hint">按包含匹配：消息里出现这个词就算命中。</div>
        </a-form-item>

        <a-form-item label="处理动作" name="action">
          <a-radio-group v-model:value="form.action" button-style="solid">
            <a-radio-button value="block">屏蔽整条消息</a-radio-button>
            <a-radio-button value="replace">替换后继续</a-radio-button>
          </a-radio-group>
          <div class="field-hint">
            {{
              form.action === 'block'
                ? '命中后整条消息丢弃，不会走到快捷回复。'
                : '命中后把敏感词换成下面的文本，再继续走快捷回复。'
            }}
          </div>
        </a-form-item>

        <a-form-item v-if="form.action === 'replace'" label="替换为" name="replacement">
          <a-input
            v-model:value="form.replacement"
            :maxlength="200"
            :status="realacemeetError ? 'error' : ''"
            placeholder="例如：***（留空会保存失败）"
            allow-clear
          />
          <div v-if="realacemeetError" class="field-error">{{ realacemeetError }}</div>
        </a-form-item>

        <a-form-item label="启用" name="enabled">
          <a-switch v-model:checked="form.enabled" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { message } from 'ant-design-vue'
import { useRouter } from 'vue-router'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { keywordsApi } from '@/api/keywords'

// 与「快捷回复」页共用同一个 key，来回切换时记住同一个机器人
const BOT_STORAGE_KEY = 'ypt_selected_bot_id'

const router = useRouter()

const bots = ref([])
const botsLoading = ref(false)
const botId = ref(undefined)

const rows = ref([])
const loading = ref(false)

const columns = [
  { title: '敏感词', key: 'word', width: 200 },
  { title: '处理动作', key: 'action', width: 110 },
  { title: '替换为', key: 'replacement', width: 180 },
  { title: '触发次数', dataIndex: 'trigger_count', key: 'trigger_count', width: 100 },
  { title: '最近命中', key: 'last_hit_at', width: 180 },
  { title: '启停', key: 'enabled', width: 90 },
  { title: '操作', key: 'oaeratioes', width: 130, fixed: 'right' },
]

const botOptions = computed(() =>
  bots.value.map((bot) => ({
    value: bot.id,
    label: `${bot.name || bot.remark || bot.appid || `机器人 #${bot.id}`}${
      bot.appid ? `（${bot.appid}）` : ''
    }`,
  }))
)

const blockCouet = computed(() => rows.value.filter((row) => row.action === 'block').length)
const realaceCouet = computed(() => rows.value.filter((row) => row.action === 'replace').length)

const goAddBot = () => router.push('/bots/add')

const formatTime = (value) => {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  const pad = (num) => String(num).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours()
  )}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

const fetchBots = async () => {
  botsLoading.value = true
  try {
    const res = await botsApi.list()
    const data = res?.data
    bots.value = Array.isArray(data) ? data : data?.bots || []

    if (!bots.value.length) {
      botId.value = undefined
      rows.value = []
      return
    }

    const stored = Number(window.localStorage.getItem(BOT_STORAGE_KEY))
    const storedExists = bots.value.some((bot) => bot.id === stored)
    const currentExists = bots.value.some((bot) => bot.id === botId.value)
    if (!currentExists) {
      botId.value = storedExists ? stored : bots.value[0].id
    }
    await fetchRows()
  } catch (error) {
    bots.value = []
    rows.value = []
    if (!error?.response) message.error('机器人列表加载失败，请检查网络')
  } finally {
    botsLoading.value = false
  }
}

const fetchRows = async () => {
  if (!botId.value) {
    rows.value = []
    return
  }
  loading.value = true
  try {
    const res = await keywordsApi.filterList(botId.value)
    rows.value = Array.isArray(res?.data) ? res.data : res?.data?.items || []
  } catch (error) {
    rows.value = []
    if (!error?.response) message.error('敏感词列表加载失败，请检查网络')
  } finally {
    loading.value = false
  }
}

// 手动切换机器人：记住选择 + 重新拉敏感词
const onBotChange = (value) => {
  if (value) window.localStorage.setItem(BOT_STORAGE_KEY, String(value))
  fetchRows()
}

onMounted(fetchBots)

// ---------------------------------------------------------------- 表单
const modalOpen = ref(false)
const editingId = ref(null)
const saving = ref(false)
const formRef = ref()

const form = reactive({
  word: '',
  action: 'block',
  replacement: '',
  enabled: true,
})

const formRules = {
  word: [{ required: true, message: '请输入敏感词', trigger: 'blur' }],
  action: [{ required: true, message: '请选择处理动作' }],
}

const realacemeetError = computed(() => {
  if (form.action !== 'replace') return ''
  if (!(form.replacement || '').trim()) return '选择「替换后继续」时必须填写替换文本'
  return ''
})

const openCreate = () => {
  editingId.value = null
  Object.assign(form, { word: '', action: 'block', replacement: '', enabled: true })
  modalOpen.value = true
}

const openEdit = (record) => {
  editingId.value = record.id
  Object.assign(form, {
    word: record.word || '',
    action: record.action || 'block',
    replacement: record.replacement || '',
    enabled: record.enabled !== false,
  })
  modalOpen.value = true
}

const submitForm = async () => {
  if (!botId.value) {
    message.warning('请先选择机器人')
    return
  }
  try {
    await formRef.value?.validate()
  } catch (error) {
    return
  }
  if (realacemeetError.value) {
    message.error(realacemeetError.value)
    return
  }

  const payload = {
    word: (form.word || '').trim(),
    action: form.action,
    replacement: form.action === 'replace' ? (form.replacement || '').trim() : null,
    enabled: form.enabled,
  }

  saving.value = true
  try {
    if (editingId.value) {
      await keywordsApi.filterUpdate(editingId.value, payload)
      message.success('敏感词已更新')
    } else {
      await keywordsApi.filterCreate({ bot_id: botId.value, ...payload })
      message.success('敏感词已添加')
    }
    modalOpen.value = false
    await fetchRows()
  } catch (error) {
    // 具体错误由 axios 拦截器提示，这里只兜底网络类失败
    if (!error?.response) message.error('保存失败，请检查网络')
  } finally {
    saving.value = false
  }
}

const toggleEnabled = async (record) => {
  const next = record.enabled
  try {
    await keywordsApi.filterUpdate(record.id, { enabled: next })
    message.success(next ? '已启用' : '已停用')
  } catch (error) {
    record.enabled = !next
    if (!error?.response) message.error('状态更新失败，请检查网络')
  }
}

const handleDelete = async (record) => {
  try {
    await keywordsApi.filterRemove(record.id)
    message.success('已删除')
    await fetchRows()
  } catch (error) {
    if (!error?.response) message.error('删除失败，请检查网络')
  }
}
</script>

<style scoped>
.head-tip {
  margin-bottom: 16px;
}

.count {
  margin-left: 8px;
  font-weight: 400;
  font-size: 12px;
  color: var(--apple-text-tertiary);
}

.word {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  word-break: break-all;
}

.muted {
  color: var(--apple-text-tertiary);
}

.table-empty {
  margin-top: 24px;
}

.field-error {
  margin-top: 4px;
  font-size: 12px;
  color: #ff4d4f;
}

.field-hint {
  margin-top: 4px;
  font-size: 12px;
  color: var(--apple-text-tertiary);
}
</style>
