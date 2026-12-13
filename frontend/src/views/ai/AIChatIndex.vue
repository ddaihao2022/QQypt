<template>
  <div class="ai-index">
    <PageHeader
      title="AI 对话"
      subtitle="给机器人接上平台模型：群里 @ 它、或私聊它就能自动回复，按 token 扣额度"
    />

    <a-spin :spinning="loading">
      <a-alert
        v-if="!loading && account.balance <= 0"
        type="warning"
        show-icon
        class="mb"
        message="AI 额度不足"
        description="余额为 0 时机器人不会用 AI 回复。额度按 token 消耗，和消息条数套餐分开。"
      >
        <template #action>
          <a-button size="small" type="primary" @click="goQuota">去购买</a-button>
        </template>
      </a-alert>

      <a-card :bordered="false" class="section">
        <div class="head-row">
          <div class="figures">
            <div class="fig">
              <div class="fig-label">当前额度</div>
              <div class="fig-value">{{ formatTokens(account.balance) }}<span>token</span></div>
            </div>
            <div class="fig">
              <div class="fig-label">本月消耗</div>
              <div class="fig-value">{{ formatTokens(account.month_cost) }}<span>token</span></div>
            </div>
            <div class="fig">
              <div class="fig-label">本月调用</div>
              <div class="fig-value">{{ account.month_calls }}<span>次</span></div>
            </div>
          </div>
          <a-space>
            <a-button @click="goQuota">购买额度</a-button>
            <a-button :loading="loading" @click="load">刷新</a-button>
          </a-space>
        </div>
      </a-card>

      <a-card :bordered="false" class="section">
        <template #title>机器人</template>
        <template #extra>
          <span class="hint">共 {{ bots.length }} 台</span>
        </template>

        <a-table
          v-if="bots.length"
          :columns="columns"
          :data-source="bots"
          :pagination="false"
          row-key="bot_id"
          size="middle"
          :custom-row="(record) => ({ onClick: () => goConfig(record), style: 'cursor: pointer' })"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'name'">
              <div class="bot-name">{{ record.name }}</div>
              <div class="bot-appid">{{ record.appid }}</div>
            </template>
            <template v-else-if="column.key === 'enabled'">
              <a-tag :color="record.enabled ? 'green' : 'default'">
                {{ record.enabled ? '已开启' : '未开启' }}
              </a-tag>
              <a-tag v-if="record.online" color="blue" :bordered="false">在线</a-tag>
            </template>
            <template v-else-if="column.key === 'model'">
              <span v-if="record.model_code">{{ modelName(record.model_code) }}</span>
              <span v-else class="muted">默认模型</span>
            </template>
            <template v-else-if="column.key === 'month_cost'">
              <span v-if="record.month_cost > 0">{{ formatTokens(record.month_cost) }}</span>
              <span v-else class="muted">—</span>
            </template>
            <template v-else-if="column.key === 'action'">
              <a-button type="link" size="small" @click.stop="goConfig(record)">
                {{ record.enabled ? '配置' : '去开启' }}
              </a-button>
            </template>
          </template>
        </a-table>

        <a-empty v-else-if="!loading" description="还没有绑定机器人">
          <a-button type="primary" @click="goBots">去绑定</a-button>
        </a-empty>
      </a-card>
    </a-spin>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import PageHeader from '@/components/PageHeader.vue'
import { aiChatApi, formatTokens } from '@/api/aiChat'

const router = useRouter()
const loading = ref(false)
const bots = ref([])
const models = ref([])

const account = reactive({
  balance: 0,
  month_cost: 0,
  month_calls: 0,
  month_tokens_in: 0,
  month_tokens_out: 0,
})

const columns = [
  { title: '机器人', key: 'name', width: 240 },
  { title: 'AI 状态', key: 'enabled', width: 160 },
  { title: '模型', key: 'model', width: 180 },
  { title: '记忆轮数', key: 'context_turns', dataIndex: 'context_turns', width: 100 },
  { title: '本月调用', key: 'month_calls', dataIndex: 'month_calls', width: 100 },
  { title: '本月消耗', key: 'month_cost', width: 120 },
  { title: '操作', key: 'action', width: 100, fixed: 'right' },
]

const modelName = (code) => {
  const hit = models.value.find((m) => m.code === code)
  return hit ? hit.name : code
}

async function load() {
  loading.value = true
  try {
    const [ovResp, modelResp] = await Promise.all([
      aiChatApi.overview(),
      aiChatApi.models(),
    ])
    const data = ovResp.data || {}
    Object.assign(account, data.account || {})
    bots.value = data.bots || []
    models.value = modelResp.data || []
  } finally {
    loading.value = false
  }
}

const goConfig = (record) => router.push(`/bots/${record.bot_id}/ai`)
const goQuota = () => router.push('/billing/ai')
const goBots = () => router.push('/bots')

onMounted(load)
</script>

<style scoped>
.ai-index {
  max-width: 1120px;
}
.section {
  margin-bottom: 16px;
  border-radius: 16px;
}
.head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
}
.figures {
  display: flex;
  gap: 40px;
  flex-wrap: wrap;
}
.fig-label {
  font-size: 13px;
  color: var(--brand-text-secondary);
  margin-bottom: 4px;
}
.fig-value {
  font-size: 26px;
  font-weight: 800;
  letter-spacing: -0.03em;
  font-variant-numeric: tabular-nums;
}
.fig-value span {
  font-size: 12px;
  font-weight: 500;
  color: var(--brand-text-secondary);
  margin-left: 4px;
  letter-spacing: 0;
}
.bot-name {
  font-weight: 600;
}
.bot-appid {
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.hint {
  font-size: 12px;
  color: var(--brand-text-secondary);
}
.muted {
  color: var(--brand-text-secondary);
}
.mb {
  margin-bottom: 16px;
}
</style>
