<template>
  <div>
    <PageHeader
      title="消息预设"
      subtitle="键盘按钮、Markdown 文案、图文卡片都存成模板，配快捷回复时直接拿来用，不用手写 JSON"
    >
      <template #extra>
        <a-button type="primary" @click="openEditor()">
          <PlusOutlined /> 新建预设
        </a-button>
        <a-button :loading="loading" @click="load">刷新</a-button>
      </template>
    </PageHeader>

    <a-tabs v-model:activeKey="kind" @change="load">
      <a-tab-pane key="" tab="全部" />
      <a-tab-pane key="keyboard" tab="键盘按钮" />
      <a-tab-pane key="markdown" tab="Markdown" />
      <a-tab-pane key="card" tab="图文卡片" />
    </a-tabs>

    <a-empty v-if="!rows.length && !loading" description="还没有预设" />

    <a-row v-else :gutter="[16, 16]">
      <a-col v-for="p in rows" :key="p.id" :xs="24" :md="12" :xl="8">
        <a-card size="small" class="preset-card">
          <template #title>
            <a-space>
              <span class="name">{{ p.name }}</span>
              <a-tag v-if="p.builtin" color="blue">内置</a-tag>
              <a-tag>{{ kindLabel(p.kind) }}</a-tag>
            </a-space>
          </template>
          <template #extra>
            <a-space v-if="!p.builtin">
              <a @click="openEditor(p)">编辑</a>
              <a-popconfirm title="确认删除？" @confirm="remove(p)">
                <a class="danger">删除</a>
              </a-popconfirm>
            </a-space>
            <span v-else class="muted">只读</span>
          </template>

          <div class="desc">{{ p.description || '无描述' }}</div>

          <!-- 渲染预览 -->
          <div class="preview">
            <template v-if="p.kind === 'keyboard'">
              <div v-for="(row, i) in keyboardRows(p)" :key="i" class="kbd-row">
                <a-button
                  v-for="btn in row.buttons || []"
                  :key="btn.id || btn.action?.data"
                  size="small"
                  :type="btn.render_data?.style === 4 ? 'primary' : 'default'"
                >
                  {{ btn.render_data?.label || '按钮' }}
                </a-button>
              </div>
              <div v-if="!keyboardRows(p).length" class="muted">（没有解析到按钮）</div>
            </template>

            <template v-else-if="p.kind === 'card'">
              <div class="card-preview">
                <img v-if="cardOf(p).pic_url" :src="cardOf(p).pic_url" alt="" />
                <div>
                  <div class="card-title">{{ cardOf(p).title || '未填标题' }}</div>
                  <div class="muted">{{ cardOf(p).description || '未填描述' }}</div>
                </div>
              </div>
            </template>

            <template v-else>
              <pre class="md">{{ markdownOf(p) }}</pre>
            </template>
          </div>

          <div class="foot">
            <span class="muted">已使用 {{ p.use_count }} 次</span>
            <a @click="copy(p)">复制 JSON</a>
          </div>
        </a-card>
      </a-col>
    </a-row>

    <a-drawer v-model:open="editorOpen" :title="editing.id ? '编辑预设' : '新建预设'" width="640">
      <a-form layout="vertical">
        <a-form-item label="类型">
          <a-radio-group v-model:value="editing.kind" :disabled="!!editing.id">
            <a-radio value="keyboard">键盘按钮</a-radio>
            <a-radio value="markdown">Markdown</a-radio>
            <a-radio value="card">图文卡片</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="名称" required>
          <a-input v-model:value="editing.name" placeholder="例如：每日签到按钮" />
        </a-form-item>
        <a-form-item label="说明">
          <a-input v-model:value="editing.description" placeholder="这个预设用在什么场景" />
        </a-form-item>
        <a-form-item label="内容（JSON）" required>
          <div class="editor-bar">
            <span class="muted">直接对应回复的 extra_json</span>
            <a @click="fillSample">填充示例</a>
          </div>
          <a-textarea v-model:value="editing.payload" :rows="14" class="code" />
        </a-form-item>
      </a-form>

      <template #footer>
        <a-space>
          <a-button @click="editorOpen = false">取消</a-button>
          <a-button type="primary" :loading="saving" @click="save">保存</a-button>
        </a-space>
      </template>
    </a-drawer>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import { PlusOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { presetsApi } from '@/api/presets'

const kind = ref('')
const rows = ref([])
const loading = ref(false)
const saving = ref(false)
const editorOpen = ref(false)
// 注意：editing 的初值依赖下面的 emptyPreset()（而它又依赖 SAMPLES），
// 必须等它们都定义完再初始化，否则 setup 里直接 TDZ 报错、整页白屏。

const SAMPLES = {
  keyboard: {
    keyboard: {
      content: {
        rows: [
          {
            buttons: [
              {
                id: 'btn_1',
                render_data: { label: '点我', visited_label: '已点', style: 1 },
                action: { type: 2, permission: { type: 2 }, data: '/点我', enter: true },
              },
            ],
          },
        ],
      },
    },
  },
  markdown: {
    markdown: { content: '## 标题\n\n正文 **加粗**\n\n***\n\n- 列表项' },
  },
  card: {
    card: {
      type: 'tuwen',
      content: {
        title: '标题（1-50 字）',
        description: '描述（1-200 字）',
        url: 'https://example.com/article',
        pic_url: 'https://example.com/cover.png',
      },
    },
  },
}

const emptyPreset = () => ({
  id: null,
  kind: 'keyboard',
  name: '',
  description: '',
  payload: JSON.stringify(SAMPLES.keyboard, null, 2),
})

// 放在 emptyPreset / SAMPLES 之后（见上）
const editing = ref(emptyPreset())

const kindLabel = (k) => ({ keyboard: '键盘', markdown: 'Markdown', card: '卡片' }[k] || k)

const parse = (p) => {
  try {
    return JSON.parse(p.payload || '{}')
  } catch (e) {
    return {}
  }
}

const keyboardRows = (p) => {
  const data = parse(p)
  return data.keyboard?.content?.rows || []
}

const cardOf = (p) => parse(p).card?.content || {}

const markdownOf = (p) => parse(p).markdown?.content || '（内容解析失败）'

const load = async () => {
  loading.value = true
  try {
    const res = await presetsApi.list(kind.value || undefined)
    rows.value = res.data || []
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const openEditor = (row) => {
  editing.value = row ? { ...row } : emptyPreset()
  editorOpen.value = true
}

const fillSample = () => {
  editing.value.payload = JSON.stringify(SAMPLES[editing.value.kind] || {}, null, 2)
}

const save = async () => {
  if (!editing.value.name.trim()) {
    message.warning('请填名称')
    return
  }
  try {
    JSON.parse(editing.value.payload)
  } catch (e) {
    message.error('内容不是合法 JSON')
    return
  }

  saving.value = true
  try {
    if (editing.value.id) {
      await presetsApi.update(editing.value.id, {
        name: editing.value.name,
        description: editing.value.description,
        payload: editing.value.payload,
      })
    } else {
      await presetsApi.create({
        kind: editing.value.kind,
        name: editing.value.name,
        description: editing.value.description,
        payload: editing.value.payload,
      })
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

const remove = async (row) => {
  try {
    await presetsApi.remove(row.id)
    message.success('已删除')
    await load()
  } catch (e) {
    /* ignore */
  }
}

const copy = async (row) => {
  try {
    await navigator.clipboard.writeText(row.payload)
    message.success('JSON 已复制，可粘贴到快捷回复的「附加参数」里')
    await presetsApi.markUsed(row.id)
    await load()
  } catch (e) {
    message.warning('浏览器不允许自动复制，请打开 JSON 手动选中')
  }
}

onMounted(load)
</script>

<style scoped>
.name {
  font-weight: 600;
}
.desc {
  color: var(--apple-text-secondary);
  font-size: 12.5px;
  min-height: 34px;
}
.preview {
  margin: 10px 0 4px;
  padding: 12px;
  background: var(--apple-bg);
  border-radius: 10px;
  min-height: 66px;
}
.kbd-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}
.card-preview {
  display: flex;
  gap: 10px;
  align-items: center;
}
.card-preview img {
  width: 56px;
  height: 56px;
  object-fit: cover;
  border-radius: 8px;
  flex: none;
}
.card-title {
  font-weight: 600;
  font-size: 13px;
}
.md {
  margin: 0;
  white-space: pre-wrap;
  font-size: 12px;
  line-height: 1.7;
  color: var(--apple-text-secondary);
  max-height: 120px;
  overflow: auto;
}
.foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 8px;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.danger {
  color: #ff4d4f;
}
.editor-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
}
.code :deep(textarea) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
  line-height: 1.6;
}
</style>
