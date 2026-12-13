<template>
  <div>
    <PageHeader title="排行榜" subtitle="按机器人累计收发量或用户名下机器人数排名，用来发现头部用户与异常量">
      <template #extra>
        <a-radio-group v-model:value="metric" button-style="solid" @change="load">
          <a-radio-button value="send">发送量</a-radio-button>
          <a-radio-button value="receive">接收量</a-radio-button>
          <a-radio-button value="bots">机器人数</a-radio-button>
        </a-radio-group>
        <a-button :loading="loading" @click="load">刷新</a-button>
      </template>
    </PageHeader>

    <a-spin :spinning="loading">
      <a-empty v-if="!rows.length" description="还没有数据" />
      <div v-else class="board">
        <div v-for="r in rows" :key="r.rank" class="row" :class="`row--${r.rank}`">
          <span class="rank">{{ r.rank }}</span>
          <span class="body">
            <span class="label">{{ r.label }}</span>
            <span v-if="r.sub" class="sub mono">{{ r.sub }}</span>
          </span>
          <span class="value">{{ r.value }}</span>
          <span class="bar">
            <span class="bar-fill" :style="{ width: barWidth(r.value) }" />
          </span>
        </div>
      </div>
    </a-spin>

    <p class="hint">
      「发送量 / 接收量」是机器人开通以来的累计值（来自 `bots` 表的计数器）；
      「机器人数」按用户聚合。切换指标重新查询。
    </p>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import { insightsApi } from '@/api/insights'

const loading = ref(false)
const metric = ref('send')
const rows = ref([])

const maxValue = computed(() => Math.max(1, ...rows.value.map((r) => r.value || 0)))

const barWidth = (value) => `${Math.round(((value || 0) / maxValue.value) * 100)}%`

const load = async () => {
  loading.value = true
  try {
    const res = await insightsApi.rankings({ metric: metric.value, limit: 20 })
    rows.value = res.data || []
  } catch (e) {
    /* ignore */
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.board {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.row {
  display: grid;
  grid-template-columns: 36px minmax(180px, 1fr) 90px 160px;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  border-radius: 12px;
  background: var(--apple-surface);
  border: 1px solid var(--apple-border);
}

.row--1 {
  background: linear-gradient(90deg, #fff8e6, #fffdf7);
  border-color: #ffe3a3;
}

.row--2 {
  background: linear-gradient(90deg, #f7f8fa, #fdfdfe);
}

.row--3 {
  background: linear-gradient(90deg, #fff5f0, #fffcf9);
}

.rank {
  width: 26px;
  height: 26px;
  border-radius: 8px;
  background: var(--apple-bg);
  color: var(--apple-text-secondary);
  font-weight: 600;
  font-size: 12.5px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.row--1 .rank {
  background: #ffb340;
  color: #fff;
}
.row--2 .rank {
  background: #b8bcc4;
  color: #fff;
}
.row--3 .rank {
  background: #e08a5a;
  color: #fff;
}

.body {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.label {
  font-weight: 550;
  color: var(--apple-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sub {
  color: var(--apple-text-tertiary);
  font-size: 11.5px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.value {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
  text-align: right;
  color: var(--apple-text);
}

.bar {
  height: 6px;
  border-radius: 980px;
  background: var(--apple-bg);
  overflow: hidden;
}

.bar-fill {
  display: block;
  height: 100%;
  border-radius: 980px;
  background: linear-gradient(90deg, #4da3ff, #0071e3);
  transition: width 0.4s var(--apple-ease);
}

.hint {
  margin-top: 14px;
  color: var(--apple-text-tertiary);
  font-size: 12px;
  line-height: 1.7;
}
</style>
