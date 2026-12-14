<template>
  <div>
    <PageHeader title="资金管理" subtitle="确认到账、管理配额包与代理等级、生成卡密">
      <template #extra>
        <a-button :loading="loading" @click="reload">刷新</a-button>
      </template>
    </PageHeader>

    <a-tabs v-model:activeKey="tab" @change="reload">
      <a-tab-pane key="orders" tab="订单" />
      <a-tab-pane key="packages" tab="配额包" />
      <a-tab-pane key="levels" tab="代理等级" />
      <a-tab-pane key="cards" tab="卡密" />
      <a-tab-pane key="adjust" tab="额度调整" />
    </a-tabs>

    <!-- 订单 -->
    <template v-if="tab === 'orders'">
      <a-space style="margin-bottom: 12px" wrap>
        <a-radio-group v-model:value="orderFilter" button-style="solid" @change="loadOrders">
          <a-radio-button value="pending">待确认</a-radio-button>
          <a-radio-button value="fulfilled">已完成</a-radio-button>
          <a-radio-button value="cancelled">已取消</a-radio-button>
          <a-radio-button value="">全部</a-radio-button>
        </a-radio-group>
        <span class="muted">「确认到账」会立刻扣买家余额并交付权益</span>
      </a-space>

      <a-table
        :columns="orderColumns"
        :data-source="orders"
        :loading="loading"
        row-key="id"
        size="middle"
        :pagination="false"
        :locale="{ emptyText: '没有订单' }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'amount'">
            ¥ {{ (record.final_amount || 0).toFixed(2) }}
            <div v-if="record.discount < 1" class="muted">
              原价 {{ (record.amount || 0).toFixed(2) }}
            </div>
          </template>
          <template v-else-if="column.key === 'status'">
            <a-tag :color="orderColor(record.status)">{{ orderLabel(record.status) }}</a-tag>
            <div v-if="record.note" class="muted">{{ record.note }}</div>
          </template>
          <template v-else-if="column.key === 'action'">
            <a-space>
              <a v-if="record.status === 'pending'" @click="confirm(record)">确认到账</a>
              <a-popconfirm
                v-if="record.status === 'pending'"
                title="确认取消该订单？"
                @confirm="cancel(record)"
              >
                <a class="danger">取消</a>
              </a-popconfirm>
              <span v-if="record.status !== 'pending'" class="muted">-</span>
            </a-space>
          </template>
          <template v-else-if="column.key === 'time'">
            {{ formatTime(record.created_at) }}
          </template>
        </template>
      </a-table>
    </template>

    <!-- 配额包 -->
    <template v-else-if="tab === 'packages'">
      <a-button type="primary" style="margin-bottom: 12px" @click="openPackage()">
        <PlusOutlined /> 新增配额包
      </a-button>
      <a-table :columns="pkgColumns" :data-source="packages" row-key="id" size="middle" :pagination="false">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'price'">¥ {{ (record.price || 0).toFixed(2) }}</template>
          <template v-else-if="column.key === 'scope'">
            <a-tag v-if="record.scope === 'account'" color="blue">账户共享</a-tag>
            <a-tag v-else>机器人专属</a-tag>
          </template>
          <template v-else-if="column.key === 'enabled'">
            <a-badge :status="record.enabled ? 'success' : 'default'"
                     :text="record.enabled ? '上架' : '下架'" />
          </template>
          <template v-else-if="column.key === 'action'">
            <a-space>
              <a @click="openPackage(record)">编辑</a>
              <a-popconfirm title="确认删除？" @confirm="removePackage(record)">
                <a class="danger">删除</a>
              </a-popconfirm>
            </a-space>
          </template>
        </template>
      </a-table>
    </template>

    <!-- 代理等级 -->
    <template v-else-if="tab === 'levels'">
      <a-button type="primary" style="margin-bottom: 12px" @click="openLevel">
        <PlusOutlined /> 新增等级
      </a-button>
      <a-table :columns="levelColumns" :data-source="levels" row-key="id" size="middle" :pagination="false">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'discount'">{{ (record.discount * 10).toFixed(1) }} 折</template>
          <template v-else-if="column.key === 'commission'">
            {{ (record.commission_rate * 100).toFixed(0) }}%
          </template>
          <template v-else-if="column.key === 'price'">¥ {{ (record.price || 0).toFixed(2) }}</template>
        </template>
      </a-table>
    </template>

    <!-- 卡密 -->
    <template v-else-if="tab === 'cards'">
      <a-space style="margin-bottom: 12px" wrap>
        <a-select v-model:value="cardForm.type" style="width: 140px">
          <a-select-option value="balance">余额卡</a-select-option>
          <a-select-option value="plan">套餐卡</a-select-option>
          <a-select-option value="ai">AI 额度卡</a-select-option>
        </a-select>
        <template v-if="cardForm.type === 'plan'">
          <a-select v-model:value="cardForm.plan_id" placeholder="选套餐" style="width: 160px">
            <a-select-option v-for="p in plans" :key="p.id" :value="p.id">
              {{ p.name }}（¥{{ p.price_month }}）
            </a-select-option>
          </a-select>
          <a-select v-model:value="cardForm.period" style="width: 110px">
            <a-select-option value="month">月付</a-select-option>
            <a-select-option value="year">年付</a-select-option>
          </a-select>
        </template>
        <a-input-number
          v-else-if="cardForm.type === 'ai'"
          v-model:value="cardForm.tokens"
          :min="1000"
          :step="100000"
          addon-before="token"
          style="width: 220px"
        />
        <a-input-number v-else v-model:value="cardForm.amount" :min="1" addon-before="面额" style="width: 180px" />
        <a-input-number v-model:value="cardForm.count" :min="1" :max="500" addon-before="数量" style="width: 180px" />
        <a-input-number v-model:value="cardForm.expire_days" :min="0" addon-before="有效天" style="width: 180px" />
        <a-button type="primary" :loading="generating" @click="generateCards">生成卡密</a-button>
        <span class="muted">套餐卡：兑换后直接开通/续期；AI 额度卡：兑换后直接加 token 额度</span>
      </a-space>

      <a-table :columns="cardColumns" :data-source="cards" row-key="id" size="middle"
               :pagination="{ pageSize: 10 }">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'code'">
            <span class="mono">{{ record.code }}</span>
            <a style="margin-left: 8px" @click="copy(record.code)">复制</a>
          </template>
          <template v-else-if="column.key === 'balance'">
            <span v-if="record.type === 'plan'">—</span>
            <span v-else-if="record.type === 'ai'">
              {{ (record.tokens || 0).toLocaleString() }} token
            </span>
            <span v-else>¥ {{ (record.balance || 0).toFixed(2) }}</span>
          </template>
          <template v-else-if="column.key === 'type'">
            <a-tag v-if="record.type === 'plan'" color="blue">
              {{ record.plan_name || '套餐' }} · {{ record.period === 'year' ? '年付' : '月付' }}
            </a-tag>
            <a-tag v-else-if="record.type === 'quota'" color="purple">配额卡</a-tag>
            <a-tag v-else-if="record.type === 'ai'" color="cyan">AI 额度卡</a-tag>
            <a-tag v-else>余额卡</a-tag>
          </template>
          <template v-else-if="column.key === 'used'">
            <a-tag :color="record.used ? 'default' : 'green'">{{ record.used ? '已使用' : '未使用' }}</a-tag>
          </template>
          <template v-else-if="column.key === 'expire'">
            {{ record.expire_at ? formatTime(record.expire_at) : '不过期' }}
          </template>
        </template>
      </a-table>
    </template>

    <!-- 额度调整 -->
    <template v-else>
      <a-space wrap style="margin-bottom: 12px">
        <a-input-number
          v-model:value="adjForm.user_id"
          :min="1"
          placeholder="用户 ID"
          style="width: 160px"
        />
        <a-button :loading="adjLoading" @click="loadAdjustTarget">查询用户</a-button>
        <span class="muted">钱包余额 / AI 额度 / 机器人消息额度 / 账户共享额度，都支持正数加、负数扣</span>
      </a-space>

      <template v-if="adjTarget">
        <a-descriptions bordered size="small" :column="3" style="margin-bottom: 16px">
          <a-descriptions-item label="用户">
            {{ adjTarget.user.username }}（#{{ adjTarget.user.id }}）
          </a-descriptions-item>
          <a-descriptions-item label="钱包余额">
            ¥ {{ Number(adjTarget.user.balance || 0).toFixed(2) }}
          </a-descriptions-item>
          <a-descriptions-item label="AI 额度">
            {{ Number(adjTarget.ai_balance || 0).toLocaleString() }} token
          </a-descriptions-item>
          <a-descriptions-item label="账户共享额度">
            {{ Number(adjTarget.account_quota ?? 0).toLocaleString() }} 条
          </a-descriptions-item>
        </a-descriptions>

        <a-space direction="vertical" size="middle" style="width: 100%">
          <a-radio-group v-model:value="adjForm.scope" button-style="solid">
            <a-radio-button value="balance">钱包余额</a-radio-button>
            <a-radio-button value="ai">AI 额度</a-radio-button>
            <a-radio-button value="quota">消息额度</a-radio-button>
            <a-radio-button value="account_quota">账户共享额度</a-radio-button>
          </a-radio-group>

          <a-select
            v-if="adjForm.scope === 'quota'"
            v-model:value="adjForm.bot_id"
            placeholder="选择机器人"
            style="width: 440px"
          >
            <a-select-option v-for="b in adjTarget.bots" :key="b.id" :value="b.id">
              {{ b.name }} · 已用 {{ b.quota_used }} / {{ b.quota || '不限' }}
            </a-select-option>
          </a-select>
          <span v-if="adjForm.scope === 'quota' && !adjTarget.bots.length" class="muted">
            这个用户名下还没有机器人
          </span>

          <a-space wrap>
            <a-input-number
              v-model:value="adjForm.amount"
              :step="adjForm.scope === 'ai' ? 100000 : adjForm.scope === 'balance' ? 10 : 1000"
              style="width: 220px"
            />
            <span class="muted">
              {{ adjForm.scope === 'balance' ? '单位：元' : adjForm.scope === 'ai' ? '单位：token（折合）' : '单位：条' }}
              ，正数加、负数扣
            </span>
          </a-space>

          <a-input
            v-model:value="adjForm.description"
            placeholder="备注（会写进流水，方便以后对账）"
            style="max-width: 520px"
          />

          <a-button type="primary" :loading="adjusting" @click="submitAdjust">执行调整</a-button>
        </a-space>
      </template>
      <a-empty v-else description="先输入用户 ID 并点「查询用户」" />
    </template>

    <!-- 配额包弹窗 -->
    <a-modal v-model:open="pkgOpen" :title="pkgForm.id ? '编辑配额包' : '新增配额包'"
             @ok="savePackage" :confirm-loading="saving">
      <a-form layout="vertical">
        <a-form-item label="名称" required><a-input v-model:value="pkgForm.name" /></a-form-item>
        <a-form-item label="适用范围">
          <a-radio-group v-model:value="pkgForm.scope" button-style="solid">
            <a-radio-button value="bot">机器人专属</a-radio-button>
            <a-radio-button value="account">账户共享</a-radio-button>
          </a-radio-group>
          <div class="muted" style="margin-top: 6px">
            <template v-if="pkgForm.scope === 'account'">
              账户共享：额度进账户池，名下所有机器人通用、不重复扣费，下单不用选机器人。
            </template>
            <template v-else>
              机器人专属：额度只加在买家选中的那一台机器人上。
            </template>
            同一额度下，账户共享包建议比专属包贵 15%–20%（灵活度溢价）。
          </div>
        </a-form-item>
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="额度（条）" required>
              <a-input-number v-model:value="pkgForm.messages" :min="1" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="价格（元）" required>
              <a-input-number v-model:value="pkgForm.price" :min="0" style="width: 100%" />
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="有效天数">
          <a-input-number v-model:value="pkgForm.days" :min="1" style="width: 100%" />
          <div v-if="pkgForm.scope === 'account'" class="muted" style="margin-top: 6px">
            账户共享额度不按天回收，天数只作展示（建议填 3650，商城显示「长期有效（不按天回收）」）。
          </div>
        </a-form-item>
        <a-form-item label="描述"><a-input v-model:value="pkgForm.description" /></a-form-item>
        <a-form-item><a-switch v-model:checked="pkgForm.enabled" /> 上架</a-form-item>
      </a-form>
    </a-modal>

    <!-- 等级弹窗 -->
    <a-modal v-model:open="levelOpen" title="新增代理等级" @ok="saveLevel" :confirm-loading="saving">
      <a-form layout="vertical">
        <a-form-item label="名称" required><a-input v-model:value="levelForm.name" /></a-form-item>
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="折扣（0.8 = 八折）" required>
              <a-input-number v-model:value="levelForm.discount" :min="0.1" :max="1" :step="0.05"
                              style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="升级价（元）" required>
              <a-input-number v-model:value="levelForm.price" :min="0" style="width: 100%" />
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="分成比例（0-1）">
          <a-input-number v-model:value="levelForm.commission_rate" :min="0" :max="1" :step="0.05"
                          style="width: 100%" />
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
import { billingApi } from '@/api/billing'

const tab = ref('orders')
const loading = ref(false)
const saving = ref(false)
const generating = ref(false)

const orders = ref([])
const orderFilter = ref('pending')
const packages = ref([])
const levels = ref([])
const cards = ref([])

const pkgOpen = ref(false)
const pkgForm = ref({})
const levelOpen = ref(false)
const levelForm = ref({})
/* ---------------------------- 额度调整 ---------------------------- */

const adjLoading = ref(false)
const adjusting = ref(false)
const adjTarget = ref(null)
const adjForm = ref({
  user_id: null,
  // balance = 钱包余额；ai = AI 额度（token）；quota = 机器人消息额度（条）
  // account_quota = 账户共享额度（条，账户下所有机器人通用）
  scope: 'balance',
  amount: 0,
  bot_id: null,
  description: '',
})

const loadAdjustTarget = async () => {
  if (!adjForm.value.user_id) {
    message.warning('先填用户 ID')
    return
  }
  adjLoading.value = true
  try {
    const { data } = await billingApi.admin.adjustTarget(adjForm.value.user_id)
    adjTarget.value = data
    // 默认选第一台机器人，省一次点击
    adjForm.value.bot_id = data.bots?.[0]?.id ?? null
  } catch (e) {
    adjTarget.value = null
  } finally {
    adjLoading.value = false
  }
}

const submitAdjust = async () => {
  if (!adjTarget.value) return
  const amount = Number(adjForm.value.amount || 0)
  if (!amount) {
    message.warning('调整数量不能为 0')
    return
  }
  if (adjForm.value.scope === 'quota' && !adjForm.value.bot_id) {
    message.warning('请先选择机器人')
    return
  }
  adjusting.value = true
  try {
    const { data } = await billingApi.admin.adjust({
      user_id: adjTarget.value.user.id,
      amount,
      scope: adjForm.value.scope,
      bot_id: adjForm.value.scope === 'quota' ? adjForm.value.bot_id : null,
      description: adjForm.value.description || '管理员调整',
    })
    message.success(data?.message || '已调整')
    adjForm.value.amount = 0
    await loadAdjustTarget()
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    adjusting.value = false
  }
}

const cardForm = ref({
  count: 10,
  amount: 50,
  // AI 额度卡的面额（折合 token）
  tokens: 1000000,
  expire_days: 0,
  // balance = 余额卡；plan = 套餐卡；ai = AI 额度卡
  type: 'balance',
  plan_id: null,
  period: 'month',
})
//: 生成套餐卡时要选的套餐（只列在售的付费档）
const plans = ref([])

const orderColumns = [
  { title: '订单号', dataIndex: 'order_no', key: 'order_no', width: 200 },
  { title: '内容', dataIndex: 'title', key: 'title' },
  { title: '金额', key: 'amount', width: 120 },
  { title: '状态', key: 'status', width: 200 },
  { title: '操作', key: 'action', width: 150 },
  { title: '时间', key: 'time', width: 170 },
]

const pkgColumns = [
  { title: '名称', dataIndex: 'name', key: 'name' },
  { title: '适用范围', key: 'scope', width: 130 },
  { title: '额度', dataIndex: 'messages', key: 'messages', width: 120 },
  { title: '价格', key: 'price', width: 110 },
  { title: '天数', dataIndex: 'days', key: 'days', width: 90 },
  { title: '状态', key: 'enabled', width: 100 },
  { title: '操作', key: 'action', width: 130 },
]

const levelColumns = [
  { title: '名称', dataIndex: 'name', key: 'name' },
  { title: '折扣', key: 'discount', width: 100 },
  { title: '升级价', key: 'price', width: 110 },
  { title: '分成', key: 'commission', width: 100 },
]

const cardColumns = [
  { title: '卡密', key: 'code' },
  { title: '类型', key: 'type', width: 190 },
  { title: '面额', key: 'balance', width: 110 },
  { title: '状态', key: 'used', width: 110 },
  { title: '有效期', key: 'expire', width: 170 },
]

const orderColor = (s) =>
  ({ pending: 'orange', paid: 'blue', fulfilled: 'green', cancelled: 'default' }[s] || 'default')
const orderLabel = (s) =>
  ({ pending: '待确认', paid: '已支付', fulfilled: '已完成', cancelled: '已取消' }[s] || s)
const formatTime = (v) => formatServerTime(v)

const reload = async () => {
  loading.value = true
  try {
    if (tab.value === 'orders') await loadOrders()
    else if (tab.value === 'packages') packages.value = (await billingApi.admin.packages()).data || []
    else if (tab.value === 'levels') levels.value = (await billingApi.admin.levels()).data || []
    else {
      cards.value = (await billingApi.admin.cards({ limit: 100 })).data || []
      // 套餐卡要选套餐：顺手把在售付费档拉回来（失败不影响列表）
      try {
        const res = await billingApi.plans()
        plans.value = (res.data?.plans || []).filter((p) => Number(p.price_month) > 0)
        if (!cardForm.value.plan_id && plans.value.length) {
          cardForm.value.plan_id = plans.value[0].id
        }
      } catch (e) {
        plans.value = []
      }
    }
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

const loadOrders = async () => {
  const res = await billingApi.admin.orders({
    status: orderFilter.value || undefined,
    limit: 100,
  })
  orders.value = res.data || []
}

const confirm = async (record) => {
  try {
    const res = await billingApi.admin.confirmOrder(record.id)
    message.success('已确认并交付')
    await loadOrders()
  } catch (e) {
    /* ignore */
  }
}

const cancel = async (record) => {
  try {
    await billingApi.admin.cancelOrder(record.id)
    message.success('已取消')
    await loadOrders()
  } catch (e) {
    /* ignore */
  }
}

const openPackage = (record) => {
  pkgForm.value = record
    ? { ...record, scope: record.scope === 'account' ? 'account' : 'bot' }
    : {
        name: '',
        // 老配额包都是机器人专属，新增默认也沿用 bot
        scope: 'bot',
        messages: 10000,
        price: 10,
        days: 30,
        description: '',
        enabled: true,
      }
  pkgOpen.value = true
}

const savePackage = async () => {
  if (!pkgForm.value.name?.trim()) {
    message.warning('请填名称')
    return
  }
  saving.value = true
  try {
    const payload = {
      name: pkgForm.value.name,
      scope: pkgForm.value.scope === 'account' ? 'account' : 'bot',
      messages: pkgForm.value.messages,
      price: pkgForm.value.price,
      days: pkgForm.value.days,
      description: pkgForm.value.description,
      enabled: pkgForm.value.enabled,
    }
    if (pkgForm.value.id) {
      await billingApi.admin.updatePackage(pkgForm.value.id, payload)
    } else {
      await billingApi.admin.createPackage(payload)
    }
    message.success('已保存')
    pkgOpen.value = false
    await reload()
  } catch (e) {
    /* ignore */
  } finally {
    saving.value = false
  }
}

const removePackage = async (record) => {
  try {
    await billingApi.admin.removePackage(record.id)
    message.success('已删除')
    await reload()
  } catch (e) {
    /* ignore */
  }
}

const openLevel = () => {
  levelForm.value = { name: '', discount: 0.9, price: 50, commission_rate: 0.1 }
  levelOpen.value = true
}

const saveLevel = async () => {
  if (!levelForm.value.name?.trim()) {
    message.warning('请填名称')
    return
  }
  saving.value = true
  try {
    await billingApi.admin.createLevel(levelForm.value)
    message.success('已创建')
    levelOpen.value = false
    await reload()
  } catch (e) {
    /* ignore */
  } finally {
    saving.value = false
  }
}

const generateCards = async () => {
  const isPlanCard = cardForm.value.type === 'plan'
  const isAICard = cardForm.value.type === 'ai'
  if (isPlanCard && !cardForm.value.plan_id) {
    message.warning('套餐卡要先选一个套餐')
    return
  }
  if (isAICard && !(cardForm.value.tokens > 0)) {
    message.warning('AI 额度卡要填 token 数量')
    return
  }
  generating.value = true
  try {
    const res = await billingApi.admin.generateCards({
      count: cardForm.value.count,
      // 套餐卡 / AI 卡都不收面额：钱已经由卖卡的人付过了
      amount: isPlanCard || isAICard ? 0 : cardForm.value.amount,
      type: cardForm.value.type,
      plan_id: isPlanCard ? cardForm.value.plan_id : null,
      period: cardForm.value.period,
      tokens: isAICard ? cardForm.value.tokens : 0,
      expire_days: cardForm.value.expire_days,
    })
    message.success(`已生成 ${(res.data || []).length} 张卡密`)
    await reload()
  } catch (e) {
    /* ignore */
  } finally {
    generating.value = false
  }
}

const copy = async (text) => {
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制')
  } catch (e) {
    message.warning('浏览器不允许自动复制')
  }
}

onMounted(reload)
</script>

<style scoped>
.muted {
  color: var(--apple-text-tertiary);
  font-size: 12px;
}
.danger {
  color: #ff4d4f;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}
</style>
