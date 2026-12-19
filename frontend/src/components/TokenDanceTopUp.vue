<template>
  <a-modal
    :open="open"
    title="TokenDance 余额充值"
    :width="540"
    :footer="null"
    :mask-closable="false"
    destroy-on-close
    @cancel="close"
  >
    <!-- 第一步：输入充值金额 -->
    <div v-if="stage === 'amount'" class="topup-step">
      <a-alert
        type="info"
        show-icon
        class="mb"
        message="余额不足？为当前连接的 TokenDance 账户充值"
        description="充值订单使用你已授权的 TokenDance Key 创建，金额进入你自己的 TokenDance 账户；QBot 不代收、不抽成。金额为整数元，1–100000 元。"
      />
      <div class="field-label">充值金额（元）</div>
      <a-space wrap class="presets">
        <a-button
          v-for="p in presets"
          :key="p"
          :type="Number(amount) === p ? 'primary' : 'default'"
          @click="amount = p"
        >
          ¥{{ p }}
        </a-button>
      </a-space>
      <a-input-number
        v-model:value="amount"
        :min="1"
        :max="100000"
        :precision="0"
        :step="10"
        size="large"
        addon-before="¥"
        style="width: 100%; margin-top: 12px"
        placeholder="输入整数金额（1–100000）"
      />
      <a-alert v-if="error" type="error" show-icon class="mt" :message="error" />
      <a-button type="primary" block size="large" class="mt" :loading="creating" @click="createOrder">
        创建充值订单
      </a-button>
      <p class="hint">
        电脑端将显示微信/支付宝聚合收款码；手机端仅展示支付宝支付按钮。支付结果以 TokenDance 到账状态为准。
      </p>
    </div>

    <!-- 第二步：扫码 / 支付宝支付，每 3 秒查询到账 -->
    <div v-else-if="stage === 'pay'">
      <div class="pay-head">
        <div>
          <span class="muted">充值金额</span>
          <span class="pay-amount">¥{{ session?.amount }}</span>
        </div>
        <a-tag color="blue">等待支付</a-tag>
      </div>

      <template v-if="isMobile">
        <a-alert
          type="info"
          show-icon
          class="mb"
          message="移动端仅支持支付宝支付"
          description="点击下方按钮打开支付宝完成支付；若未安装支付宝或无法唤起，请改用电脑打开本页面扫码支付。"
        />
        <a-button
          v-if="session?.alipay_url"
          type="primary"
          size="large"
          block
          :href="session.alipay_url"
        >
          打开支付宝支付
        </a-button>
        <a-alert
          v-else
          type="warning"
          show-icon
          message="当前订单未返回支付宝深链"
          description="请改用 PC 端扫码支付，或稍后重新创建订单。"
        />
      </template>

      <template v-else>
        <div class="qr-box">
          <img v-if="qrImage" :src="qrImage" alt="TokenDance 充值二维码" class="qr-img" />
          <a-spin v-else size="large" />
        </div>
        <p class="qr-tip">请使用微信或支付宝扫码支付，支付完成后请保持窗口打开。</p>
      </template>

      <a-alert v-if="error" type="warning" show-icon class="mt" :message="error" />
      <div class="pay-state">
        <a-spin v-if="polling" size="small" />
        <span>{{ polling ? '等待 TokenDance 到账，每 3 秒查询一次…' : '等待支付结果…' }}</span>
      </div>
      <a-button block @click="close">稍后支付</a-button>
    </div>

    <!-- 已到账 -->
    <div v-else-if="stage === 'success'" class="topup-step result-step">
      <div class="result-icon ok">✓</div>
      <h3>充值已到账</h3>
      <p class="result-desc">
        充值金额 <b>¥{{ session?.amount }}</b> 已进入你的 TokenDance 账户，余额已更新。
      </p>
      <a-button type="primary" block size="large" @click="close">完成</a-button>
    </div>

    <!-- 失败/关闭/退款/过期 -->
    <div v-else class="topup-step result-step">
      <div class="result-icon bad">!</div>
      <h3>{{ failedTitle }}</h3>
      <p class="result-desc">{{ error || '本次充值未完成，请重新创建订单。' }}</p>
      <a-space direction="vertical" style="width: 100%">
        <a-button type="primary" block size="large" @click="reset">重新创建订单</a-button>
        <a-button block @click="close">关闭</a-button>
      </a-space>
    </div>
  </a-modal>
</template>

<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import QRCode from 'qrcode'
import { detailText } from '@/api'
import { aiChatApi } from '@/api/aiChat'
import { useBreakpoint } from '@/composables/useBreakpoint'

const props = defineProps({
  open: { type: Boolean, default: false },
})
const emit = defineEmits(['update:open', 'paid'])
const { isMobile } = useBreakpoint()

const presets = [10, 50, 100]
const amount = ref(10)
const stage = ref('amount') // amount | pay | success | failed
const session = ref(null)
const qrImage = ref('')
const creating = ref(false)
const polling = ref(false)
const error = ref('')
const failedTitle = ref('充值未完成')
let pollTimer = null
let pollErrorCount = 0

const STATUS_ERROR_TEXT = {
  failed: '支付失败，本次充值未完成，请重新创建订单。',
  closed: '订单已关闭，本次充值未完成，请重新创建订单。',
  refunded: '该订单已退款，未完成充值，请重新创建订单。',
}

function stopPoll() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
  polling.value = false
}

function reset() {
  stopPoll()
  stage.value = 'amount'
  session.value = null
  qrImage.value = ''
  creating.value = false
  polling.value = false
  error.value = ''
  failedTitle.value = '充值未完成'
  pollErrorCount = 0
}

function close() {
  stopPoll()
  emit('update:open', false)
}

async function drawQr(text) {
  if (!text) {
    qrImage.value = ''
    return
  }
  try {
    qrImage.value = await QRCode.toDataURL(text, { width: 250, margin: 1 })
  } catch (e) {
    qrImage.value = ''
  }
}

function expireIfNeeded(data) {
  if (data?.expired_at && Math.floor(Date.now() / 1000) >= Number(data.expired_at)) {
    stopPoll()
    stage.value = 'failed'
    failedTitle.value = '充值订单已过期'
    error.value = '订单已过期，请重新创建订单。'
    return true
  }
  return false
}

function schedulePoll() {
  stopPoll()
  polling.value = true
  pollTimer = setTimeout(pollOnce, 3000)
}

async function pollOnce() {
  pollTimer = null
  if (!props.open || stage.value !== 'pay' || !session.value?.id) {
    polling.value = false
    return
  }
  try {
    const { data } = await aiChatApi.tokendanceTopupStatus(session.value.id)
    pollErrorCount = 0
    session.value = { ...session.value, ...data }
    if (data?.status === 'paid') {
      polling.value = false
      stage.value = 'success'
      emit('paid', data)
      return
    }
    if (['failed', 'closed', 'refunded'].includes(data?.status)) {
      polling.value = false
      failedTitle.value = '充值未完成'
      error.value = STATUS_ERROR_TEXT[data.status] || '充值未完成，请重新创建订单。'
      stage.value = 'failed'
      return
    }
    if (expireIfNeeded(data)) return
    if (props.open && stage.value === 'pay') {
      polling.value = true
      pollTimer = setTimeout(pollOnce, 3000)
    }
  } catch (e) {
    pollErrorCount += 1
    const status = e?.response?.status
    const msg = detailText(e?.response?.data?.detail) || '查询充值状态失败，请稍后重试。'
    error.value = msg
    if (status === 400 || status === 409) {
      // 授权失效 / 订单非法：停止轮询并展示明确处理入口
      polling.value = false
      failedTitle.value = '充值状态查询失败'
      stage.value = 'failed'
      return
    }
    if (pollErrorCount >= 10) {
      polling.value = false
      failedTitle.value = '网络异常'
      stage.value = 'failed'
      return
    }
    if (props.open && stage.value === 'pay') {
      polling.value = true
      pollTimer = setTimeout(pollOnce, 3000)
    }
  }
}

async function createOrder() {
  if (creating.value) return
  const val = Number(amount.value)
  if (!Number.isInteger(val) || val < 1 || val > 100000) {
    error.value = '请输入 1–100000 的整数元金额。'
    return
  }
  error.value = ''
  creating.value = true
  stopPoll()
  try {
    const { data } = await aiChatApi.tokendanceCreateTopup(val)
    if (!data?.id || !data?.status) throw new Error('TokenDance 未返回有效充值订单')
    if (isMobile.value) {
      if (!data.alipay_url) {
        error.value = '当前订单未返回支付宝深链，请改用 PC 端扫码支付或稍后重试。'
        return
      }
    } else if (!data.payment_url) {
      error.value = '当前订单未返回聚合收款码内容，请稍后重试。'
      return
    }
    session.value = data
    stage.value = 'pay'
    error.value = ''
    if (!isMobile.value) await drawQr(data.payment_url)
    if (expireIfNeeded(data)) return
    schedulePoll()
  } catch (e) {
    error.value = detailText(e?.response?.data?.detail) || e?.message || '创建充值订单失败，请稍后重试'
  } finally {
    creating.value = false
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) reset()
    else stopPoll()
  },
)

onBeforeUnmount(stopPoll)
</script>

<style scoped>
.topup-step {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.field-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--brand-text-secondary);
}
.presets {
  width: 100%;
}
.pay-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
}
.pay-amount {
  font-size: 30px;
  font-weight: 800;
  color: var(--brand-text);
  margin-left: 8px;
  font-variant-numeric: tabular-nums;
}
.qr-box {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 270px;
  background: #fff;
  border-radius: 14px;
  border: 1px solid var(--brand-border, #edf1f7);
  padding: 10px;
}
.qr-img {
  width: 250px;
  height: 250px;
  display: block;
}
.qr-tip {
  text-align: center;
  color: var(--brand-text-secondary);
  font-size: 13px;
  margin: 10px 0 0;
}
.pay-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 24px;
  margin: 12px 0;
  font-size: 13px;
  color: var(--brand-text-secondary);
}
.result-step {
  align-items: center;
  text-align: center;
  padding: 14px 8px 4px;
}
.result-icon {
  width: 58px;
  height: 58px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 30px;
  font-weight: 800;
}
.result-icon.ok {
  background: #e9f9ef;
  color: #12a150;
}
.result-icon.bad {
  background: #fff2e0;
  color: #c97a0b;
}
.result-step h3 {
  margin: 4px 0 0;
  font-size: 22px;
  font-weight: 800;
  color: var(--brand-text);
}
.result-desc {
  margin: 0 0 14px;
  color: var(--brand-text-secondary);
  font-size: 14px;
  line-height: 1.7;
}
.hint {
  margin: 2px 0 0;
  font-size: 12px;
  line-height: 1.7;
  color: var(--brand-text-secondary);
}
.muted {
  color: var(--brand-text-secondary);
  font-size: 13px;
}
.mb {
  margin-bottom: 4px;
}
.mt {
  margin-top: 12px;
}
</style>
