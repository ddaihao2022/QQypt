<template>
  <header class="page-head">
    <div class="head-main">
      <div v-if="eyebrow" class="head-eyebrow">
        <span class="dot" />
        {{ eyebrow }}
      </div>
      <h1 class="head-title">{{ title }}</h1>
      <p v-if="subtitle" class="head-sub">{{ subtitle }}</p>
    </div>
    <div v-if="$slots.extra" class="head-extra">
      <slot name="extra" />
    </div>
  </header>
</template>

<script setup>
/**
 * 统一页头：品牌规范里的「大标题 + 一行说明 + 右侧操作」。
 * 标题用 900 字重和收紧字距建立层级，说明小一号且偏灰，操作右对齐。
 */
defineProps({
  title: { type: String, required: true },
  subtitle: { type: String, default: '' },
  /** 可选的小标签，例如「运营」「管理后台」 */
  eyebrow: { type: String, default: '' },
})
</script>

<style scoped>
.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px;
  margin-bottom: 22px;
  flex-wrap: wrap;
}

.head-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 10px;
  font-size: 11.5px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--brand-text-tertiary);
}

.head-eyebrow .dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--brand-lime);
  box-shadow: 0 0 0 3px rgba(201, 255, 61, 0.28);
}

.head-title {
  font-size: 28px;
  font-weight: 900;
  letter-spacing: -0.045em;
  line-height: 1.15;
  color: var(--brand-text);
  margin: 0;
}

.head-sub {
  margin: 8px 0 0;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--brand-text-secondary);
  max-width: 780px;
}

.head-extra {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

@media (max-width: 768px) {
  .page-head {
    align-items: flex-start;
    gap: 12px;
    margin-bottom: 16px;
  }
  .head-title {
    font-size: 21px;
    letter-spacing: -0.03em;
  }
  .head-sub {
    margin-top: 6px;
    font-size: 13px;
    line-height: 1.6;
  }
  /* 操作区独占一行：允许换行，别把按钮截断 */
  .head-extra {
    width: 100%;
  }
  .head-extra :deep(.ant-btn) {
    flex: 0 0 auto;
  }
  .head-extra :deep(.ant-select) {
    flex: 1 1 160px;
    min-width: 0;
  }
}
</style>
