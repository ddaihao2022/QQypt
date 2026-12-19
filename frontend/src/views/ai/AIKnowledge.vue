<template>
  <div class="ai-kb">
    <PageHeader
      title="知识库"
      subtitle="上传的资料会作为 AI 的参考资料：小知识库全量拼接，较大知识库自动走混合检索（向量 + 关键词 + FAQ），回答时标注来源。支持一次选多个文件，也能直接选整个文件夹"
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
            {{ totalCount }} 个文件 · 启用 {{ enabledCount }} 份 / {{ fmtNum(totalChars) }} 字<template v-if="disabledCount > 0"> · 已停用 {{ disabledCount }} 份</template>
          </span>
        </template>

        <!-- 检索索引状态：混合/关键词模式、向量与 FAQ 进度、规模阈值提醒 -->
        <div v-if="showIndexPanel" class="index-panel">
          <div class="index-head">
            <span class="mode-pill" :class="indexStats.mode === 'hybrid' ? 'hybrid' : 'keyword'">
              {{ modeLabel }}
            </span>
            <span :class="['index-state', indexStateClass]">
              <ThunderboltOutlined />
              {{ vectorLabel }} {{ indexStats.indexed }} / {{ indexStats.total }} 块
            </span>
            <template v-if="busy">
              <span class="hint">处理中，请稍候…</span>
            </template>
            <template v-else>
              <a v-if="indexStats.total > 0 && !indexDone" @click="runIndex">继续建</a>
              <a v-else-if="indexStats.total > 0 && indexDone" @click="rebuildIndex">重建</a>
              <span v-else class="hint">没有启用中的分块可建索引</span>
            </template>
            <span class="index-spacer" />
            <span class="hint">启用文件 {{ indexStats.files_enabled }} / {{ indexStats.files_total }} 份</span>
          </div>

          <div class="index-meta hint">{{ modeHint }}</div>

          <div class="index-progress">
            <div class="prog-row">
              <div class="prog-meta">
                <span>{{ vectorLabel }}</span>
                <span class="prog-num">
                  <template v-if="indexing">正在建索引 {{ indexProgress.done }} / {{ indexProgress.total }} 块…</template>
                  <template v-else>{{ indexStats.indexed }} / {{ indexStats.total }} 块</template>
                </span>
              </div>
              <a-progress
                :percent="indexPercent"
                size="small"
                :status="indexing ? 'active' : indexDone ? 'success' : 'normal'"
                :show-info="false"
              />
            </div>
            <div class="prog-row">
              <div class="prog-meta">
                <span>FAQ 生成</span>
                <span class="prog-num">
                  <template v-if="faqGenerating">
                    正在生成 {{ faqProgress.done }} / {{ faqProgress.total || faqChunksTotal }} 块…
                  </template>
                  <template v-else-if="faqEnabled">
                    {{ indexStats.faq_done }} / {{ faqChunksTotal }} 块已处理 · 已生成 {{ indexStats.faq_total }} 条 FAQ
                    <template v-if="faqPending > 0"> · 待处理 {{ faqPending }} 块</template>
                  </template>
                  <template v-else>平台未配置对话模型，暂不能生成 FAQ</template>
                </span>
                <a
                  v-if="faqEnabled && !busy && faqPending > 0"
                  class="prog-action"
                  @click="runFaqQueue()"
                >
                  立即生成
                </a>
              </div>
              <a-progress
                :percent="faqPercent"
                size="small"
                :status="faqGenerating ? 'active' : faqDone ? 'success' : 'normal'"
                :show-info="false"
              />
            </div>
          </div>

          <a-alert
            v-if="scaleAlert"
            :type="scaleAlert.type"
            show-icon
            class="scale-alert"
            :message="scaleAlert.message"
            :description="scaleAlert.description"
          />
          <div v-else-if="scaleOkText" class="scale-line">{{ scaleOkText }}</div>
        </div>

        <a-table
          :columns="columns"
          :data-source="files"
          :loading="listLoading"
          :row-class-name="rowClassName"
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
              {{ fmtNum(record.chars) }}
            </template>
            <template v-else-if="column.key === 'created_at'">
              {{ fmtTime(record.created_at) }}
            </template>
            <template v-else-if="column.key === 'enabled'">
              <div class="enable-cell">
                <a-switch
                  :checked="record.enabled !== false"
                  :loading="togglingIds.includes(record.id)"
                  size="small"
                  @change="(checked) => toggleFile(record, checked)"
                />
                <span :class="['enable-text', { off: record.enabled === false }]">
                  {{ record.enabled === false ? '已停用' : '已启用' }}
                </span>
              </div>
            </template>
            <template v-else-if="column.key === 'action'">
              <a-popconfirm title="删除后 AI 就不再引用这份资料，确认？" @confirm="remove(record)">
                <a class="danger">删除</a>
              </a-popconfirm>
            </template>
          </template>
        </a-table>
        <div v-if="!files.length && !listLoading" class="empty">还没有上传任何文件</div>

        <div class="kb-note">
          <InfoCircleOutlined />
          <span>
            停用后立即不参与检索和全量拼接，已建的向量索引与 FAQ 会保留；重新启用即可恢复，无需重建。停用文件不计入上方字数和全量拼接阈值。
          </span>
        </div>

        <a-alert
          v-if="totalChars > fullInjectLimit"
          type="info"
          show-icon
          class="tip"
          :message="`启用资料共 ${fmtNum(totalChars)} 字，已超过 ${fmtNum(fullInjectLimit)} 字阈值，自动切换为「混合检索（向量 + 关键词 + FAQ）」`"
          description="每轮对话只把命中的几段发给模型，消耗可控；未配置向量模型时自动降级为关键词召回，仍能命中。"
        />
        <a-alert
          v-else-if="totalChars > 0"
          type="success"
          show-icon
          class="tip"
          :message="`启用资料共 ${fmtNum(totalChars)} 字，未超过 ${fmtNum(fullInjectLimit)} 字阈值，走「全量拼接」`"
          description="每轮对话都会带上全部启用资料，回答最准，但 token 消耗也更高；停用的文件不会参与拼接。"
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
  InfoCircleOutlined,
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
//: 和后端 knowledge_rag.FULL_INJECT_LIMIT 一致：启用字数超过它就从全量拼接切到混合检索
const fullInjectLimit = 8000

/** 数字兜底：null / undefined / 非数字都按 fallback 处理，模板里不出现 NaN */
const num = (v, fallback = 0) => {
  if (v === null || v === undefined || v === '') return fallback
  const n = Number(v)
  return Number.isFinite(n) ? n : fallback
}
const fmtNum = (v) => num(v).toLocaleString('zh-CN')
const clampPercent = (done, total) => {
  if (!total) return 0
  return Math.max(0, Math.min(100, Math.round((done / total) * 100)))
}

/** 索引状态默认值：接口字段缺失或请求失败时也能安全渲染 */
const emptyIndexStats = () => ({
  total: 0,
  indexed: 0,
  all_chunks: 0,
  active_chunks: 0,
  vector_chunks: 0,
  faq_total: 0,
  faq_done: 0,
  faq_pending: 0,
  mode: 'keyword',
  rerank_available: false,
  faq_enabled: false,
  files_total: 0,
  files_enabled: 0,
  scale: null,
})

const bots = ref([])
const botsLoading = ref(false)
const botId = ref(null)

const files = ref([])
//: 启用文件总字数（口径由后端 total_chars 给出）
const totalChars = ref(0)
const allChars = ref(0)
const enabledCount = ref(0)
const totalCount = ref(0)
const listLoading = ref(false)
//: 正在切换启停的文件 id，用于开关 loading，避免重复点击
const togglingIds = ref([])
//: 这台机器人的知识库总开关状态（在「AI 对话」页控制）
const knowledgeEnabled = ref(false)

const fileInput = ref(null)
const dirInput = ref(null)
const dragging = ref(false)

const uploading = ref(false)
const justFinished = ref(false)
const progress = ref({ done: 0, total: 0 })
const failed = ref([])

// AI 索引 / FAQ
const indexStats = ref(emptyIndexStats())
const indexing = ref(false)
const indexProgress = ref({ done: 0, total: 0 })
const faqGenerating = ref(false)
const faqProgress = ref({ done: 0, total: 0 })
//: 索引状态是否成功拿到过；请求失败时不展示一堆 0 误导用户
const indexStatusOk = ref(false)

const columns = [
  { title: '文件名', key: 'filename', width: 300 },
  { title: '大小', key: 'size', width: 90 },
  { title: '字数', key: 'chars', width: 100 },
  { title: '上传时间', key: 'created_at', width: 150 },
  { title: '参与检索', key: 'enabled', width: 140 },
  { title: '操作', key: 'action', width: 80 },
]

const percent = computed(() => {
  if (!progress.value.total) return 0
  return Math.round((progress.value.done / progress.value.total) * 100)
})

const busy = computed(() => indexing.value || faqGenerating.value)

const disabledCount = computed(() => {
  const local = files.value.filter((f) => f.enabled === false).length
  if (local) return local
  return Math.max(num(totalCount.value) - num(enabledCount.value), 0)
})

const indexPercent = computed(() => {
  if (indexing.value) {
    const total = num(indexProgress.value.total)
    // 总数还没拿到时不知道分母，先以当前已推进的数量当分母，避免进度条显示 0
    const denom = total || num(indexProgress.value.done)
    return clampPercent(num(indexProgress.value.done), denom)
  }
  return clampPercent(num(indexStats.value.indexed), num(indexStats.value.total))
})

const faqPercent = computed(() => {
  // FAQ 进度按分块算：faq_done / (faq_done + faq_pending)；faq_total 是已生成的 FAQ 条数
  const chunkTotal = num(indexStats.value.faq_done) + num(indexStats.value.faq_pending)
  if (faqGenerating.value) {
    const total = num(faqProgress.value.total) || chunkTotal
    return clampPercent(num(faqProgress.value.done), total)
  }
  return clampPercent(num(indexStats.value.faq_done), chunkTotal)
})

const faqEnabled = computed(() => !!indexStats.value.faq_enabled)
const faqPending = computed(() => num(indexStats.value.faq_pending))
const faqChunksTotal = computed(() => num(indexStats.value.faq_done) + num(indexStats.value.faq_pending))
const faqDone = computed(() => {
  return faqEnabled.value && faqChunksTotal.value > 0 && faqPending.value <= 0
})

const indexDone = computed(() => {
  const total = num(indexStats.value.total)
  return total > 0 && num(indexStats.value.indexed) >= total
})
const indexStateClass = computed(() => {
  if (indexDone.value) return 'done'
  return num(indexStats.value.total) > 0 ? 'partial' : ''
})

const modeLabel = computed(() => (indexStats.value.mode === 'hybrid' ? '混合检索' : '关键词检索'))
const vectorLabel = computed(() => (indexStats.value.mode === 'hybrid' ? '向量索引' : '关键词索引'))
const modeHint = computed(() => {
  const s = indexStats.value
  const parts = []
  if (s.mode === 'hybrid') {
    parts.push('向量 + 关键词 + FAQ 多路召回，RRF 融合')
  } else {
    parts.push('未配置向量模型，当前用关键词 + 同义标签 + FAQ 召回')
  }
  if (s.rerank_available) parts.push('已配置重排模型')
  else parts.push('未配置重排模型，按融合顺序返回')
  return parts.join(' · ')
})

const showIndexPanel = computed(
  () =>
    indexStatusOk.value &&
    (files.value.length > 0 ||
      num(indexStats.value.all_chunks) > 0 ||
      num(indexStats.value.total) > 0 ||
      num(indexStats.value.faq_total) > 0)
)

const scaleInfo = computed(() => {
  const s = indexStats.value.scale
  return s && typeof s === 'object' ? s : null
})
const scaleLevel = computed(() => {
  const level = scaleInfo.value?.level
  return level === 'near' || level === 'migrate' ? level : 'ok'
})
const scaleAlert = computed(() => {
  const s = scaleInfo.value
  if (!s || scaleLevel.value === 'ok') return null
  const parts = [`当前启用 ${num(s.active_chunks, num(indexStats.value.active_chunks))} 块`]
  if (s.warn_threshold !== undefined && s.warn_threshold !== null) {
    parts.push(`告警阈值 ${num(s.warn_threshold)} 块`)
  }
  if (s.threshold !== undefined && s.threshold !== null) {
    parts.push(`迁移阈值 ${num(s.threshold)} 块`)
  }
  if (s.engine) parts.push(`当前引擎 ${s.engine}`)
  return {
    type: scaleLevel.value === 'migrate' ? 'error' : 'warning',
    message:
      s.message ||
      (scaleLevel.value === 'migrate'
        ? '知识库分块数已超过迁移阈值，建议尽快迁移到向量引擎'
        : '知识库分块数接近阈值，建议提前规划迁移到向量引擎'),
    description: `${parts.join('，')}。`,
  }
})
const scaleOkText = computed(() => {
  const s = scaleInfo.value
  if (!s || scaleLevel.value !== 'ok') return ''
  const active = num(s.active_chunks, num(indexStats.value.active_chunks))
  const parts = [s.message || `规模正常：启用 ${active} 块`]
  if (!s.message) {
    if (s.warn_threshold !== undefined && s.warn_threshold !== null) {
      parts.push(`告警阈值 ${num(s.warn_threshold)} 块`)
    }
    if (s.threshold !== undefined && s.threshold !== null) {
      parts.push(`迁移阈值 ${num(s.threshold)} 块`)
    }
  }
  if (s.engine) parts.push(`引擎 ${s.engine}`)
  return parts.join(' · ')
})

const fmtSize = (n) => {
  const v = num(n)
  if (v >= 1024 * 1024) return `${(v / 1024 / 1024).toFixed(1)} MB`
  if (v >= 1024) return `${(v / 1024).toFixed(0)} KB`
  return `${v} B`
}
const fmtTime = (v) => formatDateTime(v, { seconds: false }) || '-'

const rowClassName = (record) => (record && record.enabled === false ? 'kb-row-off' : '')

const allowed = (name) => {
  const lower = (name || '').toLowerCase()
  return ACCEPT_EXTS.some((ext) => lower.endsWith(ext))
}

async function loadBots() {
  botsLoading.value = true
  try {
    const resp = await botsApi.list()
    const list = resp?.data?.bots
    bots.value = Array.isArray(list) ? list : []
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
  } catch (e) {
    bots.value = []
  } finally {
    botsLoading.value = false
  }
}

async function loadList() {
  if (!botId.value) return
  listLoading.value = true
  try {
    const resp = await aiChatApi.listKnowledge(botId.value)
    const data = resp?.data && typeof resp.data === 'object' ? resp.data : {}
    const items = Array.isArray(data.items) ? data.items : []
    files.value = items
      .filter((f) => f && typeof f === 'object')
      .map((f) => ({
        ...f,
        // 旧接口没有 enabled 字段时按「启用」处理，避免全部文件被误显示成停用
        enabled: f.enabled !== false,
        chars: num(f.chars),
      }))
    const enabledSum = files.value
      .filter((f) => f.enabled)
      .reduce((sum, f) => sum + num(f.chars), 0)
    // total_chars 是启用文件总字数；重新启用/停用后以后端口径为准
    totalChars.value =
      data.total_chars === undefined || data.total_chars === null
        ? enabledSum
        : num(data.total_chars)
    allChars.value =
      data.all_chars === undefined || data.all_chars === null
        ? files.value.reduce((sum, f) => sum + num(f.chars), 0)
        : num(data.all_chars)
    enabledCount.value =
      data.enabled_count === undefined || data.enabled_count === null
        ? files.value.filter((f) => f.enabled).length
        : num(data.enabled_count)
    totalCount.value =
      data.total_count === undefined || data.total_count === null
        ? files.value.length
        : num(data.total_count)
  } catch (e) {
    files.value = []
    totalChars.value = 0
    allChars.value = 0
    enabledCount.value = 0
    totalCount.value = 0
  } finally {
    listLoading.value = false
  }
  await Promise.all([loadToggle(), loadIndexStatus()])
}

async function loadIndexStatus() {
  if (!botId.value) return
  try {
    const resp = await aiChatApi.indexStatus(botId.value)
    const data = resp?.data && typeof resp.data === 'object' ? resp.data : {}
    const merged = { ...emptyIndexStats(), ...data }
    for (const key of [
      'total', 'indexed', 'all_chunks', 'active_chunks', 'vector_chunks',
      'faq_total', 'faq_done', 'faq_pending', 'files_total', 'files_enabled',
    ]) {
      merged[key] = num(merged[key])
    }
    merged.mode = merged.mode === 'hybrid' ? 'hybrid' : 'keyword'
    merged.rerank_available = !!merged.rerank_available
    merged.faq_enabled = !!merged.faq_enabled
    merged.scale = merged.scale && typeof merged.scale === 'object' ? merged.scale : null
    indexStats.value = merged
    indexStatusOk.value = true
  } catch (e) {
    indexStats.value = emptyIndexStats()
    indexStatusOk.value = false
  }
}

/** 上传完成后主动问一句：要不要建索引 */
function askIndex() {
  const unindexed = Math.max(num(indexStats.value.total) - num(indexStats.value.indexed), 0)
  if (unindexed <= 0) return

  Modal.confirm({
    title: '要不要建一份检索索引？',
    width: 520,
    okText: '建索引',
    cancelText: '先不用',
    content: h('div', { style: 'line-height:1.85;font-size:13px' }, [
      h(
        'p',
        { style: 'margin:0 0 10px' },
        '混合检索要同时看「字面」和「语义」：只靠关键词时，你问「定价」、文档里写「多少钱」可能对不上；给分块补同义词标签、生成 FAQ 后，口语化问法也能被关键词召回；配置了向量模型还会额外做语义召回。'
      ),
      h(
        'p',
        { style: 'margin:0 0 10px;color:#146bff;font-weight:600' },
        'AI 会给每段补充同义词和常见问法，命中率明显提升。'
      ),
      h(
        'p',
        { style: 'margin:0;color:#5b6472' },
        `本次有 ${unindexed} 个分块待处理，大约 1–2 分钟，会消耗少量额度。建完后若平台开启了 FAQ 生成，会自动接着生成 FAQ。之后新增文件再建一次即可。`
      ),
    ]),
    onOk: () => runIndex(),
  })
}

async function runIndex() {
  if (!botId.value || indexing.value) return
  indexing.value = true
  indexProgress.value = { done: num(indexStats.value.indexed), total: num(indexStats.value.total) }
  let stopped = false
  try {
    let guard = 0
    let stalled = 0
    for (;;) {
      guard += 1
      if (guard > 1000) {
        stopped = true
        break
      }
      const resp = await aiChatApi.buildIndex(botId.value, 6)
      const data = resp?.data && typeof resp.data === 'object' ? resp.data : {}
      const progressed = num(data.done ?? data.processed ?? 0)
      indexProgress.value = {
        done: num(indexProgress.value.done) + progressed,
        total: num(indexProgress.value.total),
      }
      if (!num(data.remaining)) break
      if (progressed <= 0) {
        // 后端连续没有推进（比如上游报错）：停手让用户稍后重试，避免死循环
        stalled += 1
        if (stalled >= 3) {
          stopped = true
          break
        }
      } else {
        stalled = 0
      }
    }
    await loadIndexStatus()
    if (stopped) message.warning('索引还没有全部建完，可以稍后点「继续建」接着处理')
    else message.success('索引建好了，之后提问会更容易命中')

    // build 完且平台开启 FAQ：自动循环 generateFaq 直到 remaining=0
    if (indexStats.value.faq_enabled && num(indexStats.value.faq_pending) > 0) {
      await runFaqQueue({ auto: true })
    }
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '建索引失败，可以稍后重试')
  } finally {
    indexing.value = false
    await loadIndexStatus()
  }
}

/** 循环生成 FAQ：每批 limit=3，直到后端返回 remaining=0；连续无进展时停手防死循环 */
async function runFaqQueue(options) {
  const auto = !!(options && options.auto)
  if (!botId.value || faqGenerating.value) return
  if (!indexStats.value.faq_enabled) return
  const beforeFaqTotal = num(indexStats.value.faq_total)
  const beforeDone = num(indexStats.value.faq_done)
  faqGenerating.value = true
  faqProgress.value = {
    done: beforeDone,
    total: beforeDone + num(indexStats.value.faq_pending),
  }
  let failedTotal = 0
  let stopped = false
  try {
    let guard = 0
    let stalled = 0
    for (;;) {
      guard += 1
      if (guard > 2000) {
        stopped = true
        break
      }
      const resp = await aiChatApi.generateFaq(botId.value, 3)
      const data = resp?.data && typeof resp.data === 'object' ? resp.data : {}
      const progressed = num(data.done ?? data.processed ?? 0)
      failedTotal += num(data.failed)
      faqProgress.value = {
        done: num(faqProgress.value.done) + progressed,
        total: num(faqProgress.value.total),
      }
      if (!num(data.remaining)) break
      if (progressed <= 0) {
        stalled += 1
        if (stalled >= 3) {
          stopped = true
          break
        }
      } else {
        stalled = 0
      }
    }
    await loadIndexStatus()
    // faq_total 是生成的 FAQ 条数（不是块数），用它的增量报「新增 X 条」才准确
    const added = Math.max(num(indexStats.value.faq_total) - beforeFaqTotal, 0)
    if (stopped) {
      message.warning('FAQ 还没有全部生成完，可以稍后点「立即生成」继续')
    } else if (added > 0) {
      message.success(
        `FAQ 生成完成，新增 ${added} 条` + (failedTotal > 0 ? `（${failedTotal} 块失败已跳过）` : '')
      )
    } else if (failedTotal > 0) {
      message.warning(`FAQ 生成未成功，${failedTotal} 块失败已跳过，可稍后重试`)
    } else if (!auto) {
      message.info('没有需要生成 FAQ 的分块')
    }
  } catch (error) {
    const text = detailText(error?.response?.data?.detail)
    message.error(text || 'FAQ 生成失败，可以稍后重试')
  } finally {
    faqGenerating.value = false
    await loadIndexStatus()
  }
}

async function rebuildIndex() {
  Modal.confirm({
    title: '重新建索引？',
    content: '会清空现有索引再跑一遍，耗时和消耗同上；开启 FAQ 生成时，建完索引后会继续生成 FAQ。',
    okText: '重新建',
    cancelText: '取消',
    onOk: async () => {
      try {
        await aiChatApi.resetIndex(botId.value)
        await loadIndexStatus()
        await runIndex()
      } catch (error) {
        const text = detailText(error?.response?.data?.detail)
        message.error(text || '重置索引失败，请稍后重试')
      }
    },
  })
}

/** 单份资料启停：停用立即生效，后端保留索引与 FAQ，重新启用无需重建 */
async function toggleFile(record, checked) {
  if (!botId.value || !record || record.id === undefined || record.id === null) return
  if (togglingIds.value.includes(record.id)) return
  const next = !!checked
  const prev = record.enabled !== false
  if (prev === next) return

  // 乐观更新开关，失败回滚；随后 loadList 用后端最新 total_chars / 索引状态校准
  record.enabled = next
  togglingIds.value = [...togglingIds.value, record.id]
  try {
    await aiChatApi.updateKnowledge(botId.value, record.id, { enabled: next })
    message.success(next ? '已启用，这份资料重新参与检索' : '已停用，这份资料立即不再参与检索')
    await loadList()
  } catch (error) {
    record.enabled = prev
    const text = detailText(error?.response?.data?.detail)
    message.error(text || '操作失败，请稍后重试')
  } finally {
    togglingIds.value = togglingIds.value.filter((id) => id !== record.id)
  }
}

/** 顺手读一下开关状态：传了资料却没开，是最常见的「为什么 AI 没用上」 */
async function loadToggle() {
  if (!botId.value) return
  try {
    const resp = await aiChatApi.getConfig(botId.value)
    knowledgeEnabled.value = !!resp?.data?.knowledge_enabled
  } catch (e) {
    knowledgeEnabled.value = false
  }
}

const goBotAI = () => router.push(`/bots/${botId.value}/ai`)

function onBotChange(v) {
  localStorage.setItem('ai-kb-bot', String(v))
  justFinished.value = false
  failed.value = []
  // 切机器人时先清空上一个机器人的展示，避免旧数据串台
  files.value = []
  totalChars.value = 0
  allChars.value = 0
  enabledCount.value = 0
  totalCount.value = 0
  indexStats.value = emptyIndexStats()
  indexStatusOk.value = false
  faqProgress.value = { done: 0, total: 0 }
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
      const resp = await aiChatApi.uploadKnowledgeBatch(botId.value, batch)
      const data = resp?.data || {}
      okCount += num(data.ok_count)
      for (const r of Array.isArray(data.results) ? data.results : []) {
        if (r && !r.ok) failed.value.push({ name: r.filename, error: r.error || '提取失败' })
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
/* ---------------- 检索索引状态 ---------------- */
.index-panel {
  padding: 12px 14px;
  margin-bottom: 12px;
  border-radius: 12px;
  background: #f5f9ff;
  border: 1px solid #dceaff;
}
.index-head {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 13px;
}
.index-spacer {
  flex: 1;
}
.mode-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 700;
  line-height: 1.7;
}
.mode-pill.hybrid {
  color: #146bff;
  background: #e8f0ff;
}
.mode-pill.keyword {
  color: #8a6d3b;
  background: #fff3d6;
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
.index-meta {
  margin: 6px 0 10px;
  line-height: 1.6;
}
.index-progress {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 10px 24px;
}
.prog-row {
  min-width: 0;
}
.prog-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--brand-text);
  margin-bottom: 2px;
}
.prog-num {
  color: var(--brand-text-secondary);
  font-variant-numeric: tabular-nums;
}
.prog-action {
  margin-left: auto;
  font-size: 12px;
}
.scale-alert {
  margin-top: 12px;
}
.scale-line {
  margin-top: 10px;
  font-size: 12px;
  color: var(--brand-text-secondary);
  line-height: 1.6;
}
/* ---------------- 文件启停 ---------------- */
.enable-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}
.enable-text {
  font-size: 12px;
  color: #10b981;
  white-space: nowrap;
}
.enable-text.off {
  color: var(--brand-text-secondary);
}
.ai-kb :deep(tr.kb-row-off > td) {
  background: #fafbfd;
}
.ai-kb :deep(tr.kb-row-off > td .file-name) {
  color: var(--brand-text-secondary);
}
.kb-note {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: 12px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--brand-text-secondary);
}
.kb-note :deep(.anticon) {
  margin-top: 3px;
  color: #146bff;
  flex-shrink: 0;
}
.empty-bot {
  margin-top: 60px;
}
</style>
