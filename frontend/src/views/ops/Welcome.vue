<template>
  <div>
    <PageHeader
      title="欢迎语与消息尾巴"
      subtitle="机器人被拉进群、被添加好友时自动打招呼；每条回复自动追加固定文案"
    >
      <template #extra>
        <a-select
          v-model:value="botId"
          style="width: 240px"
          placeholder="选择机器人"
          :options="botOptions"
          @change="onBotChange"
        />
        <a-button :disabled="!botId" @click="reload" :loading="loading">刷新</a-button>
      </template>
    </PageHeader>

    <a-empty v-if="!botId" description="先选一个机器人" />

    <a-tabs v-else v-model:activeKey="tab">
      <!-- ============ 欢迎语 ============ -->
      <a-tab-pane key="welcome" tab="欢迎语">
        <div class="bar">
          <span class="muted">默认在「机器人被拉进群」时触发</span>
          <a-button type="primary" size="small" @click="openEditor()">
            <PlusOutlined /> 新建欢迎语
          </a-button>
        </div>

        <a-empty v-if="!welcomeList.length && !loading" description="还没有配置欢迎语">
          <template #description>
            <div>还没有配置欢迎语，机器人入群时不会打招呼</div>
          </template>
        </a-empty>

        <a-row v-else :gutter="[16, 16]">
          <a-col v-for="w in welcomeList" :key="w.id" :xs="24" :lg="12">
            <a-card size="small">
              <template #title>
                <a-space>
                  <span>{{ w.name || '未命名欢迎语' }}</span>
                  <a-tag :color="w.enabled ? 'green' : 'default'">
                    {{ w.enabled ? '启用' : '停用' }}
                  </a-tag>
                  <a-tag>{{ kindLabel(w.kind) }}</a-tag>
                </a-space>
              </template>
              <template #extra>
                <a-space>
                  <a @click="openEditor(w)">编辑</a>
                  <a-popconfirm title="确认删除？" @confirm="removeWelcome(w)">
                    <a class="danger">删除</a>
                  </a-popconfirm>
                </a-space>
              </template>

              <div class="content-preview">{{ w.content }}</div>
              <div class="meta">
                触发：{{ (w.trigger_events || []).map(eventLabel).join('、') || '未配置' }}
                · 已发送 {{ w.trigger_count }} 次
              </div>
            </a-card>
          </a-col>
        </a-row>
      </a-tab-pane>

      <!-- ============ 消息尾巴 ============ -->
      <a-tab-pane key="tail" tab="消息尾巴">
        <a-row :gutter="16">
          <a-col :xs="24" :lg="14">
            <a-card size="small" title="尾巴内容">
              <a-form layout="vertical">
                <a-form-item label="追加位置">
                  <a-radio-group v-model:value="tail.position">
                    <a-radio value="append">追加到末尾</a-radio>
                    <a-radio value="prepend">放到开头</a-radio>
                  </a-radio-group>
                </a-form-item>
                <a-form-item label="分隔符">
                  <a-input v-model:value="tail.separator" style="width: 160px" />
                  <span class="muted" style="margin-left: 8px">默认两个换行</span>
                </a-form-item>
                <a-form-item label="生效消息类型">
                  <a-checkbox-group v-model:value="tailKinds" :options="kindOptions" />
                  <div class="muted">卡片与富媒体没有可拼接的文本位，只能选文本或 Markdown</div>
                </a-form-item>
                <a-form-item label="尾巴内容">
                  <a-textarea
                    v-model:value="tail.content"
                    :rows="4"
                    placeholder="例如：—— 由 XX 平台托管"
                  />
                </a-form-item>
                <a-form-item>
                  <a-switch v-model:checked="tail.enabled" />
                  <span class="muted" style="margin-left: 8px">启用（内容为空时自动视为关闭）</span>
                </a-form-item>
                <a-button type="primary" :loading="savingTail" @click="saveTail">保存尾巴</a-button>
              </a-form>
            </a-card>
          </a-col>

          <a-col :xs="24" :lg="10">
            <a-card size="small" title="效果预览">
              <div class="bubble">{{ previewText }}</div>
              <div class="muted" style="margin-top: 10px">
                只影响机器人发出的文本与 Markdown 消息，不影响卡片、图片和已有规则内容本身。
              </div>
            </a-card>
          </a-col>
        </a-row>
      </a-tab-pane>
    </a-tabs>

    <!-- 编辑抽屉 -->
    <a-drawer v-model:open="editorOpen" :title="editing.id ? '编辑欢迎语' : '新建欢迎语'" width="620">
      <a-form layout="vertical">
        <a-form-item label="备注名">
          <a-input v-model:value="editing.name" placeholder="例如：默认入群欢迎" />
        </a-form-item>

        <a-form-item label="触发事件">
          <a-checkbox-group v-model:value="editing.trigger_events" :options="triggerOptions" />
        </a-form-item>

        <a-form-item label="消息类型">
          <a-radio-group v-model:value="editing.kind">
            <a-radio value="text">文本</a-radio>
            <a-radio value="markdown">Markdown</a-radio>
            <a-radio value="card">图文卡片</a-radio>
          </a-radio-group>
        </a-form-item>

        <a-form-item label="内容">
          <a-textarea
            v-model:value="editing.content"
            :rows="5"
            :placeholder="
              editing.kind === 'card' ? '卡片标题（简短说明）' : '欢迎新群！发送「帮助」查看功能'
            "
          />
        </a-form-item>

        <a-form-item
          v-if="editing.kind !== 'text'"
          label="附加参数（JSON）"
          :extra="extraHint"
        >
          <a-textarea v-model:value="editing.extra_json" :rows="5" class="code" />
        </a-form-item>

        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="适用场景">
              <a-checkbox-group v-model:value="sceneList" :options="sceneOptions" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="延迟发送（秒）">
              <a-input-number
                v-model:value="editing.delay_seconds"
                :min="0"
                :max="300"
                style="width: 100%"
              />
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item>
          <a-switch v-model:checked="editing.enabled" />
          <span class="muted" style="margin-left: 8px">启用</span>
        </a-form-item>
      </a-form>

      <template #footer>
        <a-space>
          <a-button @click="editorOpen = false">取消</a-button>
          <a-button type="primary" :loading="saving" @click="saveWelcome">保存</a-button>
        </a-space>
      </template>
    </a-drawer>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import { PlusOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { opsApi } from '@/api/ops'

const bots = ref([])
const botId = ref(null)
const loading = ref(false)
const saving = ref(false)
const savingTail = ref(false)
const tab = ref('welcome')

const emptyWelcome = () => ({
  id: null,
  name: '',
  content: '',
  kind: 'text',
  extra_json: '{}',
  trigger_events: ['GROUP_ADD_ROBOT'],
  scenes: null,
  delay_seconds: 0,
  enabled: true,
})

const welcomeList = ref([])
const editorOpen = ref(false)
const editing = ref(emptyWelcome())
const sceneList = ref([])

const tail = ref({ content: '', position: 'append', separator: '\n\n', enabled: false })
const tailKinds = ref(['text', 'markdown'])

const botOptions = computed(() =>
  bots.value.map((b) => ({ label: `${b.name || b.appid}（${b.appid}）`, value: b.id })),
)

const triggerOptions = [
  { label: '机器人被拉进群', value: 'GROUP_ADD_ROBOT' },
  { label: '用户添加机器人', value: 'FRIEND_ADD' },
  { label: '用户单聊首次发言', value: 'C2C_MESSAGE_CREATE' },
]

const kindOptions = [
  { label: '文本', value: 'text' },
  { label: 'Markdown', value: 'markdown' },
]

const sceneOptions = [
  { label: '群聊', value: 'group' },
  { label: '单聊', value: 'c2c' },
]

const kindLabel = (k) => ({ text: '文本', markdown: 'Markdown', card: '卡片' }[k] || k)

const eventLabel = (e) =>
  ({ GROUP_ADD_ROBOT: '入群', FRIEND_ADD: '加好友', C2C_MESSAGE_CREATE: '单聊发言' }[e] || e)

const extraHint = computed(() =>
  editing.value.kind === 'card'
    ? '需要 {"card":{"type":"tuwen","content":{"title":"","description":"","url":"","pic_url":""}}}'
    : '可选：{"keyboard":{"content":{"rows":[{"buttons":[...]}]}}}',
)

const previewText = computed(() => {  const body = '可用命令：帮助 / 签到'
  const sep = tail.value.separator ?? '\n\n'
  if (!tail.value.content) return body
  if (!tail.value.enabled) return body
  return tail.value.position === 'prepend'
    ? `${tail.value.content}${sep}${body}`
    : `${body}${sep}${tail.value.content}`
})

const loadBots = async () => {
  try {
    const res = await botsApi.list({ limit: 100 })
    bots.value = res.data?.bots || []
    const saved = Number(localStorage.getItem('ypt.currentBotId') || 0)
    const hit = bots.value.find((b) => b.id === saved)
    botId.value = (hit || bots.value[0])?.id || null
    if (botId.value) await reload()
  } catch (e) {
    /* ignore */
  }
}

const onBotChange = () => {
  if (botId.value) localStorage.setItem('ypt.currentBotId', String(botId.value))
  reload()
}

const reload = async () => {
  if (!botId.value) return
  loading.value = true
  try {
    const [w, t] = await Promise.all([
      opsApi.listWelcome(botId.value),
      opsApi.getTail(botId.value),
    ])
    welcomeList.value = w.data || []
    const tv = t.data || {}
    tail.value = {
      content: tv.content || '',
      position: tv.position || 'append',
      separator: tv.separator ?? '\n\n',
      enabled: !!tv.enabled,
    }
    tailKinds.value = tv.kinds ? tv.kinds.split(',').filter(Boolean) : ['text', 'markdown']
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const openEditor = (row) => {
  if (row) {
    editing.value = { ...row, extra_json: row.extra_json || '{}' }
    sceneList.value = row.scenes ? row.scenes.split(',').filter(Boolean) : []
  } else {
    editing.value = emptyWelcome()
    sceneList.value = []
  }
  editorOpen.value = true
}

const saveWelcome = async () => {
  if (!editing.value.content.trim()) {
    message.warning('内容不能为空')
    return
  }
  if (editing.value.kind !== 'text') {
    try {
      JSON.parse(editing.value.extra_json || '{}')
    } catch (e) {
      message.error('附加参数不是合法 JSON')
      return
    }
  }
  saving.value = true
  try {
    const payload = {
      ...editing.value,
      scenes: sceneList.value.length ? sceneList.value.join(',') : null,
    }
    delete payload.id
    delete payload.trigger_count
    delete payload.created_at
    delete payload.bot_id

    if (editing.value.id) {
      await opsApi.updateWelcome(editing.value.id, payload)
    } else {
      await opsApi.createWelcome({ ...payload, bot_id: botId.value })
    }
    message.success('已保存')
    editorOpen.value = false
    await reload()
  } catch (e) {
    /* ignore */
  } finally {
    saving.value = false
  }
}

const removeWelcome = async (row) => {
  try {
    await opsApi.removeWelcome(row.id)
    message.success('已删除')
    await reload()
  } catch (e) {
    /* ignore */
  }
}

const saveTail = async () => {
  savingTail.value = true
  try {
    await opsApi.saveTail(botId.value, {
      content: tail.value.content,
      position: tail.value.position,
      separator: tail.value.separator ?? '\n\n',
      kinds: tailKinds.value.join(','),
      enabled: tail.value.enabled,
    })
    message.success('尾巴已保存')
    await reload()
  } catch (e) {
    /* ignore */
  } finally {
    savingTail.value = false
  }
}

onMounted(loadBots)
</script>

<style scoped>
.bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.content-preview {
  white-space: pre-wrap;
  color: var(--apple-text);
  line-height: 1.7;
}
.meta {
  margin-top: 10px;
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.danger {
  color: #ff4d4f;
}
.code :deep(textarea) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
}
.bubble {
  background: var(--apple-bg);
  border-radius: 12px;
  padding: 12px 14px;
  white-space: pre-wrap;
  line-height: 1.7;
  font-size: 13.5px;
}
</style>
