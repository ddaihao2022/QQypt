<template>
  <div class="ai-kb">
    <PageHeader
      title="知识库"
      subtitle="上传的资料会拼进 AI 的系统提示词，回答时优先引用。支持一次选多个文件，也能直接选整个文件夹"
    />

    <!-- 选机器人 -->
    <a-card :bordered="false" class="section">
      <div class="bot-row">
        <span class="label">知识库属于哪台机器人</span>
        <a-select
          v-model:value="botId"
          placeholder="选择机器人"
          style="width: 320px"
          :loading="botsLoading"
          show-search
          option-filter-prop="label"
          @change="onBotChange"
        >
          <a-select-option
            v-for="b in bots"
            :key="b.id"
            :value="b.id"
            :label="b.remark || b.bot_name || b.bot_appid"
          >
            {{ b.remark || b.bot_name || b.bot_appid }}
          </a-select-option>
        </a-select>
        <span v-if="!bots.length && !botsLoading" class="hint">
          还没有机器人，先去「我的机器人」绑定
        </span>
      </div>
    </a-card>

    <template v-if="botId">
      <!-- 上传区 -->
      <a-card :bordered="false" class="section">
        <div
          class="drop-zone"
          :class="{ dragging }"
          @dragover.prevent="dragging = true"
          @dragleave.prevent="dragging = false"
          @drop.prevent="onDrop"
          @click="pickFiles"
        >
          <InboxOutlined class="drop-icon" />
          <div class="drop-title">把文件拖到这里，或点击选择</div>
          <div class="drop-hint">
            支持 {{ acceptLabel }}，单文件 ≤ 5MB；可以多选，也可以整批拖一个文件夹进来
          </div>
        </div>

        <div class="upload-actions">
          <a-button @click.stop="pickFiles">
            <FileAddOutlined />
            选择文件
          </a-button>
          <a-button @click.stop="pickFolder">
            <FolderOpenOutlined />
            选择文件夹
          </a-button>
          <span class="hint">文件夹会递归扫描里面的文件，不支持的格式自动跳过</span>
        </div>

        <!-- 进度 -->
        <div v-if="uploading || justFinished" class="progress-box">
          <a-progress
            :percent="percent"
            :status="uploading ? 'active' : failed.length ? 'exception' : 'success'"
            size="small"
          />
          <div class="progress-text">
            <span v-if="uploading">正在上传 {{ progress.done }} / {{ progress.total }}…</span>
            <span v-else>
              完成：成功 {{ progress.done - failed.length }} 个<template v-if="failed.length">，失败 {{ failed.length }} 个</template>
            </span>
          </div>
          <div v-if="failed.length" class="failed-list">
            <div v-for="f in failed.slice(0, 8)" :key="f.name" class="failed-item">
              <span class="failed-name">{{ f.name }}</span>
              <span class="failed-err">{{ f.error }}</span>
            </div>
            <div v-if="failed.length > 8" class="hint">还有 {{ failed.length - 8 }} 个失败项未显示</div>
          </div>
        </div>

        <input ref="fileInput" type="file" multiple hidden :accept="acceptTypes" @change="onPick" />
        <input ref="dirInput" type="file" webkitdirectory hidden @change="onPick" />
      </a-card>

      <!-- 文件列表 -->
      <a-card :bordered="false" class="section">
        <template #title>已上传</template>
        <template #extra>
          <span class="hint">
            {{ files.length }} 个文件 · {{ totalChars.toLocaleString() }} 字
          </span>
        </template>

        <div v-if="indexStats.total" class="index-bar">
          <template v-if="indexing">
            <a-progress
              :percent="indexPercent"
              size="small"
              :show-info="false"
              style="flex: 1; margin: 0"
            />
            <span class="hint">
              正在建索引 {{ indexProgress.done }} / {{ indexProgress.total }}
            </span>
          </template>
          <template v-else>
            <span
              :class="[
                'index-state',
                indexStats.indexed >= indexStats.total ? 'done' : 'partial',
              ]"
            >
              <ThunderboltOutlined />
              AI 索引 {{ indexStats.indexed }} / {{ indexStats.total }} 块
            </span>
            <a v-if="indexStats.indexed < indexStats.total" @click="runIndex">继续建</a>
            <a v-else @click="rebuildIndex">重建</a>
          </template>
        </div>

        <a-table
          :columns="columns"
          :data-source="files"
          :loading="listLoading"
          row-key="id"
          size="small"
          :pagination="{ pageSize: 20, showSizeChanger: false }"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'filename'">
              <FileTextOutlined class="file-icon" />
              <span class="file-name">{{ record.filename }}</span>
            </template>
            <template v-else-if="column.key === 'size'">
              {{ fmtSize(record.size_bytes) }}
            </template>
            <template v-else-if="column.key === 'chars'">
              {{ record.chars.toLocaleString() }}
            </template>
            <template v-else-if="column.key === 'created_at'">
              {{ fmtTime(record.created_at) }}
            </template>
            <template v-else-if="column.key === 'action'">
              <a-popconfirm title="删除后 AI 就不再引用这份资料，确认？" @confirm="remove(record)">
                <a class="danger">删除</a>
              </a-popconfirm>
            </template>
          </template>
        </a-table>
        <div v-if="!files.length && !listLoading" class="empty">还没有上传任何文件</div>

        <a-alert
          v-if="totalChars > fullInjectLimit"
          type="info"
          show-icon
          class="tip"
          :message="`共 ${totalChars.toLocaleString()} 字，已超过 ${fullInjectLimit.toLocaleString()} 字阈值，自动切换为「关键词检索」`"
          description="每轮对话只把命中的几段发给模型，消耗可控，但可能漏掉部分资料。"
        />
        <a-alert
          v-else-if="totalChars > 0"
          type="success"
          show-icon
          class="tip"
          :message="`共 ${totalChars.toLocaleString()} 字，未超过 ${fullInjectLimit.toLocaleString()} 字阈值，走「全量拼接」`"
          description="每轮对话都会带上全部资料，回答最准，但 token 消耗也更高。"
        />
        <a-alert
          v-if="totalChars > 0 && !knowledgeEnabled"
          type="warning"
          show-icon
          class="tip"
          message="知识库还没有启用"
          description="资料已上传并完成切块，但机器人的「启用知识库」开关是关的，AI 回答时不会引用它们。"
        >
          <template #action>
            <a-button size="small" type="primary" @click="goBotAI">去开启</a-button>
          </template>
        </a-alert>
      </a-card>
    </template>

    <a-empty v-else description="先选一台机器人" class="empty-bot" />
  </div>
</template>

<script setup>
import { ref, computed, onMounted, h } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  FileAddOutlined,
  FileTextOutlined,
  FolderOpenOutlined,
  InboxOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { detailText } from '@/api'
import { aiChatApi } from '@/api/aiChat'
import { botsApi } from '@/api/bots'
import { formatDateTime } from '@/utils/time'

const router = useRouter()

const ACCEPT_EXTS = [
  '.txt', '.md', '.markdown', '.csv', '.json',
  '.yml', '.yaml', '.pdf', '.docx', '.xlsx',
]
const acceptTypes = ACCEPT_EXTS.join(',')
const acceptLabel = 'txt / md / csv / json / yml / pdf / docx / xlsx'
//: 一批最多传几个：太多了请求体过大，太小了来回次数多
const BATCH_SIZE = 10
//: 和后端 knowledge_rag.FULL_INJECT_LIMIT 一致
const fullInjectLimit = 8000

const bots = ref([])
const botsLoading = ref(false)
const botId = ref(null)

const files = ref([])
const totalChars = ref(0)
const listLoading = ref(false)
//: 这台机器人的知识库开关状态（在「AI 对话」页控制）
const knowledgeEnabled = ref(false)

const fileInput = ref(null)
const dirInput = ref(null)
const dragging = ref(false)

const uploading = ref(false)
const justFinished = ref(false)
const progress = ref({ done: 0, total: 0 })
const failed = ref([])

// AI 索引
const indexStats = ref({ total: 0, indexed: 0 })
const indexing = ref(false)
const indexProgress = ref({ done: 0, total: 0 })

const columns = [
  { title: '文件名', key: 'filename', width: 320 },
  { title: '大小', key: 'size', width: 100 },
  { title: '字数', key: 'chars', width: 110 },
  { title: '上传时间', key: 'created_at', width: 160 },
  { title: '操作', key: 'action', width: 90 },
]

const percent = computed(() => {
  if (!progress.value.total) return 0
  return Math.round((progress.value.done / progress.value.total) * 100)
})

const indexPercent = computed(() => {
  if (!indexProgress.value.total) return 0
  return Math.round((indexProgress.value.done / indexProgress.value.total) * 100)
})

const fmtSize = (n) => {
  const v = Number(n || 0)
  if (v >= 1024 * 1024) return `${(v / 1024 / 1024).toFixed(1)} MB`
  if (v >= 1024) return `${(v / 1024).toFixed(0)} KB`
  return `${v} B`
}
const fmtTime = (v) => formatDateTime(v, { seconds: false }) || '-'

const allowed = (name) => {
  const lower = (name || '').toLowerCase()
  return ACCEPT_EXTS.some((ext) => lower.endsWith(ext))
}

async function loadBots() {
  botsLoading.value = true
  try {
    const { data } = await botsApi.list()
    bots.value = Array.isArray(data.bots) ? data.bots : []
    // 恢复上次选的机器人
    const saved = Number(localStorage.getItem('ai-kb-bot') || 0)
    const hit = bots.value.find((b) => b.id === saved)
    if (hit) {
      botId.value = hit.id
      await loadList()
    } else if (bots.value.length === 1) {
      botId.value = bots.value[0].id
      await loadList()
    }
  } finally {
    botsLoading.value = false
  }
}

async function loadList() {
  if (!botId.value) return
  listLoading.value = true
  try {
    const { data } = await aiChatApi.listKnowledge(botId.value)
    files.value = data.items || []
    totalChars.value = data.total_chars || 0
  } finally {
    listLoading.value = false
  }
  loadToggle()
  loadIndexStatus()
}

async function loadIndexStatus() {
  if (!botId.value) return
  try {
    const { data } = await aiChatApi.indexStatus(botId.value)
    indexStats.value = data || { total: 0, indexed: 0 }
  } catch (e) {
    indexStats.value = { total: 0, indexed: 0 }
  }
}

/** 上传完成后主动问一句：要不要建索引 */
function askIndex() {
  const unindexed = indexStats.value.total - indexStats.value.indexed
  if (unindexed <= 0) return

  Modal.confirm({
    title: '要不要用 AI 建一份检索索引？',
    width: 520,
    okText: '建索引',
    cancelText: '先不用',
    content: h('div', { style: 'line-height:1.85;font-size:13px' }, [
      h(
        'p',
        { style: 'margin:0 0 10px' },
        '关键词检索的弱点是「词对不上」：你问「定价」，文档里写的是「多少钱」「价格」，一个字对不上就查不到。'
      ),
      h(
        'p',
        { style: 'margin:0 0 10px;color:#146bff;font-weight:600' },
        `AI 会给每段补充同义词和口语说法，命中率明显提升。`
      ),
      h(
        'p',
        { style: 'margin:0;color:#5b6472' },
        `本次有 ${unindexed} 个分块待处理，大约 1–2 分钟，会消耗少量额度。之后新增文件再建一次即可。`
      ),
    ]),
    onOk: () => runIndex(),
  })
}

async function runIndex() {
  indexing.value = true
  indexProgress.value = { done: indexStats.value.indexed, total: indexStats.value.total }
  try {
    for (;;) {
      const { data } = await aiChatApi.buildIndex(botId.value, 6)
      indexProgress.value.done += data.done || 0
      if (!data.remaining) break
    }
    await loadIndexStatus()
    message.success('索引建好了，之后提问会更容易命中')
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '建索引失败，可以稍后重试')
  } finally {
    indexing.value = false
    await loadIndexStatus()
  }
}

async function rebuildIndex() {
  Modal.confirm({
    title: '重新建索引？',
    content: '会清空现有索引再跑一遍，耗时和消耗同上。',
    okText: '重新建',
    cancelText: '取消',
    onOk: async () => {
      await aiChatApi.resetIndex(botId.value)
      await loadIndexStatus()
      await runIndex()
    },
  })
}

/** 顺手读一下开关状态：传了资料却没开，是最常见的「为什么 AI 没用上」 */
async function loadToggle() {
  try {
    const { data } = await aiChatApi.getConfig(botId.value)
    knowledgeEnabled.value = !!data.knowledge_enabled
  } catch (e) {
    knowledgeEnabled.value = false
  }
}

const goBotAI = () => router.push(`/bots/${botId.value}/ai`)

function onBotChange(v) {
  localStorage.setItem('ai-kb-bot', String(v))
  justFinished.value = false
  failed.value = []
  loadList()
}

const pickFiles = () => fileInput.value?.click()
const pickFolder = () => dirInput.value?.click()

function onPick(e) {
  const list = e.target.files
  if (list && list.length) uploadFiles(list)
  e.target.value = '' // 允许重复选同一批文件
}

function onDrop(e) {
  dragging.value = false
  const items = e.dataTransfer?.files
  if (!items || !items.length) return
  uploadFiles(items)
}

/** 按批次上传：一个请求传 10 个，比逐个传快一个数量级 */
async function uploadFiles(fileList) {
  if (uploading.value) {
    message.warning('上一批还在传，稍等')
    return
  }
  const all = Array.from(fileList)
  const usable = all.filter((f) => allowed(f.name))
  const skipped = all.length - usable.length

  if (!usable.length) {
    message.warning(`没有可上传的文件（支持 ${acceptLabel}）`)
    return
  }

  uploading.value = true
  justFinished.value = false
  failed.value = []
  progress.value = { done: 0, total: usable.length }

  let okCount = 0

  for (let i = 0; i < usable.length; i += BATCH_SIZE) {
    const batch = usable.slice(i, i + BATCH_SIZE)
    try {
      const { data } = await aiChatApi.uploadKnowledgeBatch(botId.value, batch)
      okCount += data.ok_count || 0
      for (const r of data.results || []) {
        if (!r.ok) failed.value.push({ name: r.filename, error: r.error || '提取失败' })
      }
    } catch (error) {
      const text = detailText(error?.response?.data?.detail)
      for (const f of batch) {
        failed.value.push({ name: f.name, error: text || '上传失败' })
      }
    }
    progress.value.done += batch.length
  }

  uploading.value = false
  justFinished.value = true
  await loadList()

  if (okCount > 0) {
    message.success(
      `已上传 ${okCount} 个文件` + (failed.value.length ? `，${failed.value.length} 个失败` : '')
    )
    // 传完立刻问一句要不要建索引：这时候用户正关心「怎么让 AI 用好这些资料」
    askIndex()
  } else {
    message.error('一个都没成功，看看下面的失败原因')
  }
  if (skipped > 0) {
    message.info(`跳过 ${skipped} 个不支持的文件`)
  }
}

async function remove(record) {
  try {
    await aiChatApi.deleteKnowledge(botId.value, record.id)
    message.success('已删除')
    await loadList()
  } catch (e) {
    message.error('删除失败')
  }
}

onMounted(loadBots)
</script>

<style scoped>
.ai-kb {
  max-width: 1080px;
}
.section {
  margin-bottom: 16px;
  border-radius: 16px;
}
.bot-row {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}
.label {
  font-size: 13px;
  color: var(--brand-text-secondary);
}
.drop-zone {
  border: 2px dashed #dfe5ee;
  border-radius: 14px;
  padding: 32px 20px;
  text-align: center;
  cursor: pointer;
  transition: all 0.18s;
  background: #fbfcfe;
}
.drop-zone:hover,
.drop-zone.dragging {
  border-color: #146bff;
  background: #f5f9ff;
}
.drop-icon {
  font-size: 34px;
  color: #146bff;
  margin-bottom: 8px;
}
.drop-title {
  font-size: 14px;
  font-weight: 600;
  margin-bottom: 4px;
}
.drop-hint {
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.upload-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 14px;
  flex-wrap: wrap;
}
.progress-box {
  margin-top: 16px;
}
.progress-text {
  font-size: 12.5px;
  color: var(--brand-text-secondary);
  margin-top: 4px;
}
.failed-list {
  margin-top: 8px;
  border: 1px solid #ffe2e2;
  background: #fff8f8;
  border-radius: 10px;
  padding: 8px 12px;
}
.failed-item {
  display: flex;
  gap: 10px;
  font-size: 12.5px;
  line-height: 1.9;
}
.failed-name {
  color: #333;
  flex-shrink: 0;
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.failed-err {
  color: #ef4444;
  flex: 1;
}
.file-icon {
  color: var(--brand-text-secondary);
  margin-right: 6px;
}
.file-name {
  word-break: break-all;
}
.hint {
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.danger {
  color: #ef4444;
}
.empty {
  padding: 24px;
  text-align: center;
  font-size: 13px;
  color: var(--brand-text-secondary);
}
.tip {
  margin-top: 14px;
}
.index-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 12px;
  margin-bottom: 12px;
  border-radius: 10px;
  background: #f5f9ff;
  border: 1px solid #dceaff;
  font-size: 13px;
}
.index-state {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
}
.index-state.done {
  color: #10b981;
}
.index-state.partial {
  color: #f59e0b;
}
.empty-bot {
  margin-top: 60px;
}
</style>
