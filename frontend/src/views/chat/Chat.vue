<template>
  <div class="chat-page">
    <PageHeader
      title="会话"
      subtitle="群聊与单聊在同一个列表里，按最近消息排序；点开就是完整线程，可以直接以机器人身份回一句"
    >
      <template #extra>
        <a-select
          v-model:value="botId"
          style="width: 220px"
          placeholder="选择机器人"
          :options="botOptions"
          @change="onBotChange"
        />
        <a-radio-group v-model:value="scene" button-style="solid" @change="onSceneChange">
          <a-radio-button value="all">全部</a-radio-button>
          <a-radio-button value="group">群聊</a-radio-button>
          <a-radio-button value="c2c">单聊</a-radio-button>
        </a-radio-group>
        <a-tooltip
          :title="
            sseState === 'live'
              ? '已连上实时推送（SSE），有新消息会立刻出现'
              : '实时推送重连中，暂时按 3 秒轮询兜底'
          "
        >
          <span class="live" :class="`live--${sseState}`">
            <span class="live-dot" />{{ sseState === 'live' ? '实时' : '轮询' }}
          </span>
        </a-tooltip>
      </template>
    </PageHeader>

    <a-empty v-if="!botId" description="先绑定一个机器人，才能查看会话">
      <a-button type="primary" @click="$router.push('/bots/add')">去绑定机器人</a-button>
    </a-empty>

    <div v-else class="columns">
      <!-- 左：会话列表 -->
      <aside v-show="!isMobile || mobilePane === 'list'" class="col col-conv">
        <div class="col-head">
          <span>会话</span>
          <a-button type="text" size="small" :loading="loadingConv" @click="reloadConversations">
            <ReloadOutlined />
          </a-button>
        </div>
        <div class="conv-list">
          <a-empty v-if="!conversations.length && !loadingConv" description="还没有会话" />
          <button
            v-for="c in conversations"
            :key="`${c.scene}:${c.target}`"
            class="conv"
            :class="{ 'conv--active': active && c.target === active.target && c.scene === active.scene }"
            @click="openConversation(c)"
          >
            <span class="avatar" :class="`avatar--${c.scene}`">
              {{ (c.target_label || '?').slice(0, 1) }}
            </span>
            <span class="conv-body">
              <span class="conv-top">
                <span class="conv-name">{{ c.target_label }}</span>
                <span class="conv-time">{{ shortTime(c.last_at) }}</span>
              </span>
              <span class="conv-sub">
                <a-tag :color="sceneColor(c.scene)" class="scene-tag">{{ sceneLabel(c.scene) }}</a-tag>
                <span v-if="c.last_author && c.scene !== 'c2c'" class="conv-who">{{ c.last_author }}：</span>
                {{ c.last_message || '（无消息）' }}
              </span>
            </span>
            <a-badge v-if="c.unread_count" :count="c.unread_count" size="small" />
          </button>
        </div>
      </aside>

      <!-- 中：消息线程 -->
      <section v-show="!isMobile || mobilePane === 'thread'" class="col col-thread">
        <div class="col-head">
          <a-button
            v-if="isMobile"
            type="text"
            size="small"
            class="back-btn"
            @click="mobilePane = 'list'"
          >
            <LeftOutlined /> 会话
          </a-button>
          <span v-if="active">
            <a-tag :color="sceneColor(active.scene)" style="margin-right: 6px">
              {{ sceneLabel(active.scene) }}
            </a-tag>
            <strong>{{ active.target_label }}</strong>
            <span class="mono muted" style="margin-left: 8px">{{ shortId(active.target) }}</span>
            <a
              class="mono muted"
              style="margin-left: 8px"
              @click="copy(active.target)"
            >复制 openid</a>
          </span>
          <span v-else>未选择会话</span>
          <span v-if="active" class="muted">{{ active.message_count }} 条</span>
          <a-button
            v-if="isMobile && active && active.scene !== 'channel'"
            type="link"
            size="small"
            @click="sendOpen = !sendOpen"
          >
            {{ sendOpen ? '收起发送' : '发消息' }}
          </a-button>
        </div>

        <div ref="threadRef" class="thread" @scroll="onThreadScroll">
          <a-empty v-if="!active" description="从左边选一个会话" />
          <template v-else>
            <div v-if="hasMore" class="load-more">
              <a-button size="small" :loading="loadingMore" @click="loadEarlier">加载更早</a-button>
            </div>
            <a-spin :spinning="loadingMsgs">
              <div
                v-for="m in messages"
                :key="m.key"
                class="row"
                :class="m.direction === 'in' ? 'row--in' : 'row--out'"
              >
                <div class="bubble" :class="{ 'bubble--failed': m.status === 'failed' }">
                  <div v-if="m.direction === 'in'" class="who">{{ m.author || '用户' }}</div>
                  <div class="text">{{ m.content || '（空）' }}</div>
                  <div class="meta">
                    <span>{{ shortTime(m.created_at) }}</span>
                    <a-tag v-if="m.kind !== 'text'" size="small">{{ kindLabel(m.kind) }}</a-tag>
                    <a-tag v-if="m.event_type" size="small">{{ m.event_type }}</a-tag>
                    <a-tag v-if="m.source" size="small" color="blue">{{ sourceLabel(m.source) }}</a-tag>
                    <span v-if="m.status === 'failed'" class="err" :title="m.error || ''">发送失败</span>
                  </div>
                </div>
              </div>
              <a-empty v-if="!messages.length" description="这个会话还没有消息" />
            </a-spin>
          </template>
        </div>
      </section>

      <!-- 右：发送 -->
      <aside v-show="!isMobile || sendOpen" class="col col-send">
        <div class="col-head">以机器人身份发送</div>
        <div class="send-body">
          <a-empty v-if="!active" description="先选一个会话" />
          <a-alert
            v-else-if="active.scene === 'channel'"
            type="info"
            show-icon
            message="频道会话只读"
            description="频道消息请到「机器人详情 → 频道」里发，这里的发送面板只支持群聊与单聊。"
          />
          <template v-else>
            <a-form layout="vertical">
              <a-form-item label="类型">
                <a-radio-group v-model:value="draft.kind">
                  <a-radio value="text">文本</a-radio>
                  <a-radio value="markdown">Markdown</a-radio>
                </a-radio-group>
              </a-form-item>
              <a-form-item label="内容">
                <a-textarea
                  v-model:value="draft.content"
                  :rows="7"
                  :placeholder="draft.kind === 'markdown' ? '## 标题\n正文' : '输入要说的话'"
                />
              </a-form-item>
              <a-form-item label="回复方式">
                <div class="smart-mode">
                  <a-tag color="blue">智能</a-tag>
                  <span>
                    优先主动推送；QQ 拒了（没权限 / 频控 / 用户关了主动消息）
                    就自动改成引用这个会话最近一条用户消息再发一次，不用你填 msg_id。
                  </span>
                </div>
              </a-form-item>
              <a-button
                type="primary"
                block
                :loading="sending"
                :disabled="!draft.content.trim()"
                @click="doSend"
              >
                发送
              </a-button>
              <p class="hint">
                发送结果会在「发送日志」里留痕，主动/引用哪种方式发出去的一目了然。
              </p>
            </a-form>
          </template>
        </div>
      </aside>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { parseServerTime } from '@/utils/time'
import { message } from 'ant-design-vue'
import { LeftOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { chatApi } from '@/api/chat'
import { useBreakpoint } from '@/composables/useBreakpoint'
import { useAuthStore } from '@/stores/auth'

const bots = ref([])
const botId = ref(null)
const route = useRoute()
const auth = useAuthStore()
// all = 群聊 + 单聊混在一个列表里；后两个是只看某一类
const scene = ref('all')

const conversations = ref([])
const { isMobile } = useBreakpoint()
// 手机上三栏塞不下：list=会话列表，thread=消息线程；发送面板用 sendOpen 单独开
const mobilePane = ref('list')
const sendOpen = ref(false)

const active = ref(null)
const messages = ref([])
const hasMore = ref(false)
const nextBefore = ref(null)

const loadingConv = ref(false)
const loadingMsgs = ref(false)
const loadingMore = ref(false)
const sending = ref(false)

const threadRef = ref(null)
// 只有内容和类型；回复方式由后端智能决定，不用手填 msg_id
const draft = ref({ kind: 'text', content: '' })

// 实时推送：SSE 有连接时以推送为主，轮询降级成「兜底对账」；
// SSE 断了（代理超时、后端重启）就退回快轮询，页面不会卡着不动。
const sseState = ref('connecting') // connecting | live | fallback
const POLL_FAST = { thread: 3000, conv: 6000 }
const POLL_SLOW = { thread: 15000, conv: 30000 }
let threadTimer = null
let convTimer = null
let es = null
let esRetry = null
let sseFailures = 0
let convDebounce = null
let readTimer = null

const botOptions = computed(() =>
  bots.value.map((b) => ({
    // 备注优先：备注默认就是机器人在 QQ 上的真实昵称，用户可以改成自己的叫法
    label: `${b.remark || b.name || b.appid}（${b.appid}）`,
    value: b.id,
  })),
)

const SCENE_LABELS = { group: '群聊', c2c: '单聊', channel: '频道' }
const SCENE_COLORS = { group: 'blue', c2c: 'green', channel: 'purple' }
const sceneLabel = (s) => SCENE_LABELS[s] || '会话'
const sceneColor = (s) => SCENE_COLORS[s] || 'default'

const shortTime = (v) => {
  if (!v) return ''
  const d = parseServerTime(v)
  const now = new Date()
  const sameDay = d.toDateString() === now.toDateString()
  return sameDay
    ? d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' })
}
const shortId = (v) => (v ? String(v).slice(0, 10) + '…' : '')
const kindLabel = (k) =>
  ({ text: '文本', markdown: 'MD', card: '卡片', ark: 'ARK', media: '富媒体' }[k] || k)
const sourceLabel = (s) =>
  ({
    quick_reply: '快捷回复',
    plugin: '插件',
    inbound_api: '入站转发',
    online_function: '在线函数',
    welcome: '欢迎语',
    scheduled: '定时',
  }[s] || s)

const copy = async (text) => {
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制')
  } catch (e) {
    message.warning('浏览器不允许自动复制')
  }
}

const openDeepLinkConversation = async (target, qScene) => {
  if (!target) return
  const hit = conversations.value.find(
    (c) => c.target === target && (!qScene || c.scene === qScene)
  )
  if (hit) {
    await openConversation(hit)
    return
  }
  if (qScene) {
    // 刚触发人工接管、会话列表分页尚未刷新到这条时，也能按链接直接打开线程
    await openConversation({
      scene: qScene,
      target,
      target_label: target.slice(0, 8),
      unread_count: 0,
    })
  }
}

const loadBots = async () => {
  try {
    const res = await botsApi.list({ limit: 100 })
    bots.value = res.data?.bots || []
    const saved = Number(localStorage.getItem('ypt.currentBotId') || 0)
    const qBotId = Number(route?.query?.bot_id || 0)
    const qScene = String(route?.query?.scene || '')
    const qTarget = String(route?.query?.target || '')
    if (['group', 'c2c', 'channel'].includes(qScene)) scene.value = qScene
    const hit = bots.value.find((b) => b.id === qBotId) || bots.value.find((b) => b.id === saved)
    botId.value = (hit || bots.value[0])?.id || null
    if (qBotId && hit) localStorage.setItem('ypt.currentBotId', String(botId.value))
    if (botId.value) {
      await reloadConversations()
      if (hit && qBotId === hit.id && qTarget) {
        await nextTick()
        await openDeepLinkConversation(qTarget, qScene)
      }
    }
  } catch (e) {
    /* ignore */
  }
}

const onBotChange = () => {
  if (botId.value) localStorage.setItem('ypt.currentBotId', String(botId.value))
  active.value = null
  messages.value = []
  reloadConversations()
  openStream()
}

const onSceneChange = () => {
  reloadConversations()
  openStream() // 场景变了要重订阅：服务端按场景过滤，别让群消息打扰单聊视图
}

const reloadConversations = async (silent = false) => {
  if (!botId.value) return
  if (!silent) loadingConv.value = true
  try {
    const res = await chatApi.conversations({ bot_id: botId.value, scene: scene.value })
    conversations.value = res.data?.items || []
    if (active.value) {
      const still = conversations.value.find(
        (c) => c.target === active.value.target && c.scene === active.value.scene
      )
      if (still) active.value = { ...active.value, ...still }
      else if (!silent) active.value = null
    }
  } catch (e) {
    /* ignore */
  } finally {
    if (!silent) loadingConv.value = false
  }
}

// ---------------------------------------------------------------- 已读游标

// 红点 = 这个会话里还没看过的入站消息数，游标落库在后端（conversation_reads）。
// 三个时机推进它：打开会话、开着会话收到新消息、从后台切回来。
// 本地先清零再请求，红点不用等网络回来才消失。
const markRead = async (conv) => {
  if (!conv || !botId.value) return
  if (readTimer) {
    clearTimeout(readTimer)
    readTimer = null
  }
  const hit = conversations.value.find((c) => c.target === conv.target && c.scene === conv.scene)
  if (hit) hit.unread_count = 0
  if (active.value && active.value.target === conv.target && active.value.scene === conv.scene) {
    active.value.unread_count = 0
  }
  try {
    await chatApi.read({ bot_id: botId.value, scene: conv.scene, target: conv.target })
  } catch (e) {
    return // 失败就先留着本地状态，下次轮询/推送再补
  }
  await reloadConversations(true)
}

// 消息一条条进来时没必要每条都打一次接口，攒一下再标
const scheduleMarkRead = () => {
  if (!active.value || !botId.value) return
  if (readTimer) clearTimeout(readTimer)
  readTimer = setTimeout(() => markRead(active.value), 800)
}

const openConversation = async (conv) => {
  // 会话的场景来自条目本身，不再依赖顶部筛选器
  active.value = { ...conv }
  mobilePane.value = 'thread'
  sendOpen.value = false
  messages.value = []
  hasMore.value = false
  nextBefore.value = null
  await loadMessages()
  await scrollToBottom()
  // 打开就算读过了：红点立刻清掉，游标落库后再对账一次列表
  await markRead(active.value)
}

const loadMessages = async () => {
  if (!botId.value || !active.value) return
  loadingMsgs.value = true
  try {
    const res = await chatApi.messages({
      bot_id: botId.value,
      scene: active.value.scene,
      target: active.value.target,
      limit: 50,
    })
    const data = res.data || {}
    messages.value = data.items || []
    nextBefore.value = data.next_before_at || null
    hasMore.value = !!data.next_before_at
  } catch (e) {
    /* ignore */
  } finally {
    loadingMsgs.value = false
  }
}

const loadEarlier = async () => {
  if (!nextBefore.value || !active.value) return
  loadingMore.value = true
  try {
    const res = await chatApi.messages({
      bot_id: botId.value,
      scene: active.value.scene,
      target: active.value.target,
      before_at: nextBefore.value,
      limit: 50,
    })
    const data = res.data || {}
    messages.value = [...(data.items || []), ...messages.value]
    nextBefore.value = data.next_before_at || null
    hasMore.value = !!data.next_before_at
  } catch (e) {
    /* ignore */
  } finally {
    loadingMore.value = false
  }
}

const onThreadScroll = () => {
  // 滚到顶部自动加载更早的
  const el = threadRef.value
  if (!el || !hasMore.value || loadingMore.value) return
  if (el.scrollTop < 40) loadEarlier()
}

const scrollToBottom = async () => {
  await nextTick()
  const el = threadRef.value
  if (el) el.scrollTop = el.scrollHeight
}

const isNearBottom = () => {
  const el = threadRef.value
  if (!el) return true
  return el.scrollHeight - el.scrollTop - el.clientHeight < 80
}

// 轮询只做「补差」：按 key 合并，不整页替换，免得把已经翻出来的历史记录冲掉
const refreshThread = async () => {
  if (!botId.value || !active.value || loadingMsgs.value || loadingMore.value) return
  try {
    const res = await chatApi.messages({
      bot_id: botId.value,
      scene: active.value.scene,
      target: active.value.target,
      limit: 50,
    })
    const incoming = (res.data || {}).items || []
    if (!incoming.length) return

    const keepBottom = isNearBottom()
    const map = new Map(messages.value.map((m) => [m.key, m]))
    let changed = false
    for (const m of incoming) {
      const old = map.get(m.key)
      // 状态会从 received → processed/failed，所以内容变了也要覆盖
      if (!old || old.status !== m.status || old.content !== m.content) {
        map.set(m.key, m)
        changed = true
      }
    }
    if (!changed) return
    messages.value = [...map.values()].sort(
      (a, b) => parseServerTime(a.created_at) - parseServerTime(b.created_at)
    )
    if (keepBottom) await scrollToBottom()
    // 会话开着、人也在前台：新来的消息就算读过了
    if (!document.hidden) scheduleMarkRead()
  } catch (e) {
    /* 轮询失败不打扰用户，下一轮再说 */
  }
}

const startPolling = () => {
  stopPolling()
  const slow = sseState.value === 'live'
  const threadMs = slow ? POLL_SLOW.thread : POLL_FAST.thread
  const convMs = slow ? POLL_SLOW.conv : POLL_FAST.conv
  threadTimer = setInterval(() => {
    if (!document.hidden) refreshThread()
  }, threadMs)
  convTimer = setInterval(() => {
    if (!document.hidden) reloadConversations(true)
  }, convMs)
}

const stopPolling = () => {
  if (threadTimer) clearInterval(threadTimer)
  if (convTimer) clearInterval(convTimer)
  threadTimer = null
  convTimer = null
}

// ---------------------------------------------------------------- SSE

const closeStream = () => {
  if (esRetry) {
    clearTimeout(esRetry)
    esRetry = null
  }
  if (es) {
    es.close()
    es = null
  }
}

const scheduleReconnect = () => {
  closeStream()
  const delay = Math.min(30000, 2000 * 2 ** Math.min(sseFailures, 4))
  esRetry = setTimeout(() => {
    if (!document.hidden) openStream()
  }, delay)
}

const onStreamEvent = (payload) => {
  // 只当「有变化」的信号：真实内容仍从 /chat/messages 拉最新一页
  if (!payload) return
  const matches = !active.value
    ? false
    : payload.scene === active.value.scene && payload.target === active.value.target
  if (matches) refreshThread()
  else refreshThread() // 同场景其它会话也可能有新消息；线程只有当前会话，刷一次代价很低

  if (convDebounce) clearTimeout(convDebounce)
  convDebounce = setTimeout(() => reloadConversations(true), 400)
}

const openStream = () => {
  closeStream()
  if (!botId.value || !auth.token) {
    sseState.value = 'fallback'
    return
  }
  try {
    es = new EventSource(chatApi.streamUrl(botId.value, scene.value, auth.token))
  } catch (e) {
    sseState.value = 'fallback'
    return
  }

  es.addEventListener('ready', () => {
    sseFailures = 0
    sseState.value = 'live'
    startPolling() // 换成慢轮询兜底
  })
  es.addEventListener('message', (evt) => {
    let payload = null
    try {
      payload = JSON.parse(evt.data)
    } catch (e) {
      return
    }
    onStreamEvent(payload)
  })
  es.onerror = () => {
    // EventSource 自己会重连，但后端重启/401 时可能一直空转，这里接管重连节奏
    sseFailures += 1
    if (sseState.value === 'live') sseState.value = 'fallback'
    if (es) es.close()
    es = null
    startPolling() // 立刻回到快轮询，先保证能看到新消息
    scheduleReconnect()
  }
}

const doSend = async () => {
  if (!active.value) return
  sending.value = true
  try {
    // 回复方式交给后端：能主动就主动，不行就引用这个会话最近一条用户消息
    const res = await chatApi.send({
      bot_id: botId.value,
      scene: active.value.scene,
      target: active.value.target,
      content: draft.value.content,
      kind: draft.value.kind,
    })
    const data = res.data || {}
    if (data.ok) {
      message.success(data.passive ? '已发送（引用最近一条消息）' : '已发送（主动）')
      draft.value.content = ''
      await loadMessages()
      await scrollToBottom()
      // 自己发过话，说明这个会话已经看过了：顺手把红点收掉
      await markRead(active.value)
    } else {
      message.error(data.error || '发送失败，去看发送日志')
      await loadMessages()
    }
  } catch (e) {
    /* ignore */
  } finally {
    sending.value = false
  }
}

const onVisibility = () => {
  // 从后台切回来：立刻补一次数据，推流没连上就重连
  if (document.hidden) return
  reloadConversations(true)
  refreshThread()
  scheduleMarkRead()
  if (sseState.value !== 'live') openStream()
}

onMounted(async () => {
  await loadBots()
  openStream()
  startPolling()
  document.addEventListener('visibilitychange', onVisibility)
})

onBeforeUnmount(() => {
  stopPolling()
  closeStream()
  if (convDebounce) clearTimeout(convDebounce)
  if (readTimer) clearTimeout(readTimer)
  document.removeEventListener('visibilitychange', onVisibility)
})
</script>

<style scoped>
.chat-page {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 100px);
}

.columns {
  display: flex;
  gap: 14px;
  flex: 1;
  min-height: 0;
}

.col {
  background: var(--apple-surface);
  border: 1px solid var(--apple-border);
  border-radius: 16px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  box-shadow: var(--apple-shadow-card);
}

.col-conv {
  width: 268px;
  flex: none;
}
.col-thread {
  flex: 1;
}
.col-send {
  width: 300px;
  flex: none;
}

.col-head {
  height: 48px;
  padding: 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid var(--apple-border);
  font-size: 13px;
  color: var(--apple-text-secondary);
  flex: none;
}

.conv-list {
  overflow: auto;
  padding: 8px;
}

.conv {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px;
  border: none;
  background: transparent;
  border-radius: 12px;
  cursor: pointer;
  text-align: left;
  transition: background 0.18s var(--apple-ease);
}

.conv:hover {
  background: #f5f5f7;
}

.conv--active {
  background: var(--apple-blue-soft);
}

.avatar {
  width: 30px;
  height: 30px;
  border-radius: 50%;
  background: linear-gradient(160deg, #e8f0ff, #d8e6ff);
  color: #0058b0;
  font-size: 13px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
}

.conv-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.conv-top {
  display: flex;
  justify-content: space-between;
  gap: 6px;
}

.conv-name {
  font-size: 13px;
  font-weight: 550;
  color: var(--apple-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.conv-time {
  font-size: 11px;
  color: var(--apple-text-tertiary);
  flex: none;
}

.conv-sub {
  font-size: 12px;
  color: var(--apple-text-tertiary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.scene-tag {
  margin-right: 4px;
  transform: scale(0.9);
  transform-origin: left center;
}

.conv-who {
  color: var(--apple-text-secondary);
}

.avatar--group {
  background: linear-gradient(160deg, #e8f0ff, #d8e6ff);
  color: #0058b0;
}

.avatar--c2c {
  background: linear-gradient(160deg, #e6f9ee, #d3f2e0);
  color: #0a7d43;
}

.avatar--channel {
  background: linear-gradient(160deg, #f1ebff, #e3d9ff);
  color: #5b34b3;
}

.thread {
  flex: 1;
  overflow: auto;
  padding: 16px;
  background: var(--apple-bg);
  border-radius: 0 0 16px 16px;
}

.load-more {
  text-align: center;
  margin-bottom: 10px;
}

.row {
  display: flex;
  margin-bottom: 10px;
}

.row--in {
  justify-content: flex-start;
}

.row--out {
  justify-content: flex-end;
}

.bubble {
  max-width: 72%;
  padding: 9px 12px;
  border-radius: 14px;
  background: #fff;
  border: 1px solid var(--apple-border);
  font-size: 13.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}

.row--out .bubble {
  background: var(--apple-blue);
  border-color: transparent;
  color: #fff;
}

.bubble--failed {
  border-color: #ff3b30 !important;
}

.who {
  font-size: 11.5px;
  color: var(--apple-text-tertiary);
  margin-bottom: 3px;
}

.meta {
  margin-top: 6px;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--apple-text-tertiary);
  flex-wrap: wrap;
}

.row--out .meta {
  color: rgba(255, 255, 255, 0.75);
}

.row--out .meta :deep(.ant-tag) {
  background: rgba(255, 255, 255, 0.18);
  color: #fff;
}

.err {
  color: #ff3b30;
  font-weight: 600;
}

.row--out .err {
  color: #ffe5e3;
}

.send-body {
  padding: 14px;
  overflow: auto;
}

.smart-mode {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 12px;
  line-height: 1.75;
  color: var(--apple-text-secondary);
  background: var(--apple-bg);
  border: 1px solid var(--apple-border);
  border-radius: 10px;
  padding: 8px 10px;
}

.hint {
  margin-top: 10px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--apple-text-tertiary);
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11.5px;
}

.live {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  padding: 2px 9px;
  border-radius: 980px;
  border: 1px solid var(--apple-border);
  background: var(--apple-surface);
  color: var(--apple-text-secondary);
  cursor: default;
}

.live-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #34c759;
}

.live--live .live-dot {
  box-shadow: 0 0 0 3px rgba(52, 199, 89, 0.18);
}

.live--fallback .live-dot,
.live--connecting .live-dot {
  background: #ff9f0a;
}

.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}

@media (max-width: 1100px) {
  .col-conv {
    width: 200px;
  }
  .col-send {
    width: 250px;
  }
}/* ---------------- 手机：单栏切换 ---------------- */
@media (max-width: 768px) {
  .chat-page {
    height: auto;
  }
  .columns {
    flex-direction: column;
    gap: 10px;
    height: auto;
  }
  .col-conv,
  .col-thread,
  .col-send {
    width: 100% !important;
    flex: none;
  }
  .col-conv {
    max-height: calc(100vh - 190px);
  }
  .col-thread {
    height: calc(100vh - 190px);
  }
  .col-send {
    height: auto;
    max-height: none;
  }
  .back-btn {
    margin-right: 4px;
    padding-left: 0;
  }
  .conv {
    padding: 10px 8px;
  }
  .bubble {
    max-width: 88%;
  }
}
</style>
