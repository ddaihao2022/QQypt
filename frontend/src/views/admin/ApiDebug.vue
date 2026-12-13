<template>
  <div>
    <PageHeader
      title="API 调试"
      subtitle="代任意机器人发一条消息，拿到 QQ 侧的真实返回或错误码——排查「机器人为什么不回」最直接的办法"
    >
      <template #extra>
        <a-select
          v-model:value="form.bot_id"
          style="width: 260px"
          placeholder="选择机器人"
          :options="botOptions"
        />
      </template>
    </PageHeader>

    <a-row :gutter="16">
      <a-col :xs="24" :lg="12">
        <a-card size="small" title="请求">
          <a-form layout="vertical">
            <a-form-item label="场景">
              <a-radio-group v-model:value="form.scene">
                <a-radio value="group">群聊</a-radio>
                <a-radio value="c2c">单聊</a-radio>
                <a-radio value="channel">频道</a-radio>
              </a-radio-group>
            </a-form-item>
            <a-form-item label="目标 openid" required>
              <a-input
                v-model:value="form.target"
                placeholder="group_openid / user_openid / channel_id"
              />
            </a-form-item>
            <a-form-item label="消息类型">
              <a-radio-group v-model:value="form.kind">
                <a-radio value="text">文本</a-radio>
                <a-radio value="markdown">Markdown</a-radio>
              </a-radio-group>
            </a-form-item>
            <a-form-item label="内容">
              <a-textarea v-model:value="form.content" :rows="5" placeholder="要发的内容" />
            </a-form-item>
            <a-form-item label="msg_id（可选，带上就是被动回复）">
              <a-input v-model:value="form.msg_id" placeholder="留空则主动推送" />
            </a-form-item>
            <a-button
              type="primary"
              :loading="loading"
              :disabled="!form.bot_id || !form.target"
              @click="send"
            >
              发送
            </a-button>
          </a-form>
        </a-card>
      </a-col>

      <a-col :xs="24" :lg="12">
        <a-card size="small" title="结果">
          <a-empty v-if="!result" description="还没有发起请求" />
          <template v-else>
            <a-alert
              :type="result.ok ? 'success' : 'error'"
              :message="result.ok ? '发送成功' : '发送失败'"
              :description="`耗时 ${result.latency_ms} ms`"
              show-icon
              style="margin-bottom: 12px"
            />
            <a-descriptions v-if="result.ok" :column="1" size="small" bordered>
              <a-descriptions-item label="QQ 消息 ID">
                <span class="mono">{{ result.qq_msg_id || '-' }}</span>
              </a-descriptions-item>
            </a-descriptions>
            <a-descriptions v-else :column="1" size="small" bordered>
              <a-descriptions-item label="错误码">
                <span class="mono">{{ result.error_code || '-' }}</span>
              </a-descriptions-item>
              <a-descriptions-item label="原因">
                <span class="danger">{{ result.error || '-' }}</span>
              </a-descriptions-item>
            </a-descriptions>

            <div v-if="result.raw" style="margin-top: 12px">
              <div class="muted">原始响应</div>
              <pre class="code">{{ JSON.stringify(result.raw, null, 2) }}</pre>
            </div>
          </template>
        </a-card>

        <a-card size="small" title="常见错误码对照" style="margin-top: 16px">
          <a-descriptions :column="1" size="small">
            <a-descriptions-item v-for="h in hints" :key="h.code" :label="String(h.code)">
              {{ h.text }}
            </a-descriptions-item>
          </a-descriptions>
        </a-card>
      </a-col>
    </a-row>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import { botsApi } from '@/api/bots'
import { adminApi } from '@/api/admin'

const bots = ref([])
const loading = ref(false)
const result = ref(null)

const form = ref({
  bot_id: null,
  scene: 'group',
  target: '',
  kind: 'text',
  content: '这是一条来自平台调试工具的消息',
  msg_id: '',
})

const hints = [
  { code: 304018, text: '机器人当前没有连上网关（频道场景要求 WS 在线）' },
  { code: 40034005, text: 'msg_id 已过期' },
  { code: 40054005, text: '消息被去重：同一 msg_id 的 msg_seq 重复' },
  { code: 40034105, text: '主动消息无权限：用户或群管关闭了接收' },
  { code: 11282, text: '机器人不是群管理员，群管类操作被拒' },
  { code: 100007, text: 'AppID 无效或机器人被封禁' },
]

const botOptions = computed(() =>
  bots.value.map((b) => ({ label: `${b.name || b.appid}（${b.appid}）`, value: b.id })),
)

const loadBots = async () => {
  try {
    const res = await botsApi.list({ limit: 100 })
    bots.value = res.data?.bots || []
    form.value.bot_id = bots.value[0]?.id || null
  } catch (e) {
    /* ignore */
  }
}

const send = async () => {
  loading.value = true
  result.value = null
  try {
    const res = await adminApi.apiDebug({
      bot_id: form.value.bot_id,
      scene: form.value.scene,
      target: form.value.target,
      kind: form.value.kind,
      content: form.value.content,
      msg_id: form.value.msg_id || undefined,
    })
    result.value = res.data
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

onMounted(loadBots)
</script>

<style scoped>
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.danger {
  color: #ff3b30;
}
.code {
  background: var(--apple-bg);
  border-radius: 10px;
  padding: 12px;
  font-size: 12px;
  line-height: 1.6;
  max-height: 260px;
  overflow: auto;
  margin: 6px 0 0;
}
</style>
