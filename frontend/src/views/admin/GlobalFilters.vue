<template>
  <div>
    <PageHeader
      title="平台敏感词"
      subtitle="对所有机器人生效，执行顺序在你机器人的自有规则之前；用户无法绕过"
    >
      <template #extra>
        <a-button type="primary" @click="openEditor()">
          <PlusOutlined /> 新增规则
        </a-button>
        <a-button :loading="loading" @click="load">刷新</a-button>
      </template>
    </PageHeader>

    <a-alert
      type="warning"
      show-icon
      style="margin-bottom: 16px"
      message="这里配的是平台兜底规则"
      description="选「屏蔽」会整条丢弃用户消息，机器人不会回复；选「替换」会把词替换后再继续走用户自己的快捷回复与插件。误伤会直接影响所有用户，请谨慎添加。"
    />

    <a-table
      :columns="columns"
      :data-source="rows"
      :loading="loading"
      row-key="id"
      size="middle"
      :pagination="false"
      :locale="{ emptyText: '还没有配置平台级敏感词' }"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'word'">
          <span class="word">{{ record.word }}</span>
          <div v-if="record.note" class="muted">{{ record.note }}</div>
        </template>
        <template v-else-if="column.key === 'action'">
          <a-tag :color="record.action === 'block' ? 'red' : 'orange'">
            {{ record.action === 'block' ? '屏蔽整条' : '替换' }}
          </a-tag>
          <span v-if="record.action === 'replace'" class="mono muted">
            → {{ record.replacement }}
          </span>
        </template>
        <template v-else-if="column.key === 'enabled'">
          <a-switch :checked="record.enabled" size="small" @change="(v) => toggle(record, v)" />
        </template>
        <template v-else-if="column.key === 'hits'">
          {{ record.trigger_count }}
          <div class="muted">{{ record.last_hit_at ? formatTime(record.last_hit_at) : '未命中' }}</div>
        </template>
        <template v-else-if="column.key === 'ops'">
          <a-space>
            <a @click="openEditor(record)">编辑</a>
            <a-popconfirm title="确认删除？" @confirm="remove(record)">
              <a class="danger">删除</a>
            </a-popconfirm>
          </a-space>
        </template>
      </template>
    </a-table>

    <a-modal
      v-model:open="editorOpen"
      :title="editing.id ? '编辑规则' : '新增平台敏感词'"
      @ok="save"
      :confirm-loading="saving"
    >
      <a-form layout="vertical">
        <a-form-item label="敏感词" required>
          <a-input v-model:value="editing.word" placeholder="要拦截或替换的词" />
        </a-form-item>
        <a-form-item label="处理方式">
          <a-radio-group v-model:value="editing.action">
            <a-radio value="block">屏蔽整条消息</a-radio>
            <a-radio value="replace">替换该词后继续</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item v-if="editing.action === 'replace'" label="替换成" required>
          <a-input v-model:value="editing.replacement" placeholder="例如 ***" />
        </a-form-item>
        <a-form-item label="备注">
          <a-input v-model:value="editing.note" placeholder="为什么加这条（给自己看的）" />
        </a-form-item>
        <a-form-item>
          <a-switch v-model:checked="editing.enabled" />
          <span class="muted" style="margin-left: 8px">启用</span>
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
import { adminApi } from '@/api/admin'

const loading = ref(false)
const saving = ref(false)
const rows = ref([])
const editorOpen = ref(false)

const emptyRow = () => ({
  id: null,
  word: '',
  action: 'block',
  replacement: '',
  note: '',
  enabled: true,
})

// 必须在 emptyRow 之后初始化，否则 setup 阶段就 TDZ 报错（整页白屏）
const editing = ref(emptyRow())

const columns = [
  { title: '敏感词', key: 'word', width: 260 },
  { title: '处理方式', key: 'action', width: 220 },
  { title: '启用', key: 'enabled', width: 80 },
  { title: '命中', key: 'hits', width: 160 },
  { title: '操作', key: 'ops', width: 120 },
]

const formatTime = (v) => formatServerTime(v)

const load = async () => {
  loading.value = true
  try {
    const res = await adminApi.listGlobalFilters()
    rows.value = res.data || []
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const openEditor = (row) => {
  editing.value = row ? { ...row } : emptyRow()
  editorOpen.value = true
}

const save = async () => {
  if (!editing.value.word.trim()) {
    message.warning('请填敏感词')
    return
  }
  if (editing.value.action === 'replace' && !editing.value.replacement) {
    message.warning('选择替换时必须填替换文本')
    return
  }
  saving.value = true
  try {
    const payload = {
      word: editing.value.word.trim(),
      action: editing.value.action,
      replacement: editing.value.replacement || null,
      note: editing.value.note || null,
      enabled: editing.value.enabled,
    }
    if (editing.value.id) {
      await adminApi.updateGlobalFilter(editing.value.id, payload)
    } else {
      await adminApi.createGlobalFilter(payload)
    }
    message.success('已保存')
    editorOpen.value = false
    await load()
  } catch (e) {
    /* ignore */
  } finally {
    saving.value = false
  }
}

const toggle = async (record, enabled) => {
  try {
    await adminApi.updateGlobalFilter(record.id, { enabled })
    await load()
  } catch (e) {
    /* ignore */
  }
}

const remove = async (record) => {
  try {
    await adminApi.removeGlobalFilter(record.id)
    message.success('已删除')
    await load()
  } catch (e) {
    /* ignore */
  }
}

onMounted(load)
</script>

<style scoped>
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}
.word {
  font-weight: 500;
}
.danger {
  color: #ff4d4f;
}
</style>
