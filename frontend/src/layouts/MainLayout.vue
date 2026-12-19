<template>
  <a-layout class="shell">
    <!-- 桌面：常驻侧栏 -->
    <a-layout-sider
      v-if="!isMobile"
      v-model:collapsed="collapsed"
      :trigger="null"
      collapsible
      :width="236"
      :collapsed-width="72"
      class="apple-sider"
      theme="light"
    >
      <div class="brand" :class="{ 'brand--mini': collapsed }">
        <BrandMark :size="30" />
        <template v-if="!collapsed">
          <span class="brand-name">QBot</span>
          <span class="brand-divider" />
          <span class="brand-label">机器人平台</span>
        </template>
      </div>
      <NavMenu
        :selected="selectedKeys"
        :collapsed="collapsed"
        :is-admin="authStore.isAdmin"
        @navigate="go"
      />
    </a-layout-sider>

    <!-- 手机：抽屉导航 -->
    <a-drawer
      v-if="isMobile"
      v-model:open="navOpen"
      placement="left"
      :width="272"
      :closable="false"
      :body-style="{ padding: 0, background: 'var(--apple-surface-muted)' }"
      class="nav-drawer"
    >
      <div class="brand brand--drawer">
        <BrandMark :size="30" />
        <span class="brand-name">QBot</span>
        <span class="brand-divider" />
        <span class="brand-label">机器人平台</span>
      </div>
      <NavMenu
        :selected="selectedKeys"
        :is-admin="authStore.isAdmin"
        @navigate="onNavigate"
      />
    </a-drawer>

    <a-layout>
      <a-layout-header class="topbar">
        <button
          class="collapse-btn"
          :aria-label="isMobile ? '打开菜单' : collapsed ? '展开' : '收起'"
          @click="onToggleNav"
        >
          <MenuOutlined v-if="isMobile" />
          <component v-else :is="collapsed ? MenuUnfoldOutlined : MenuFoldOutlined" />
        </button>

        <!-- 手机上顶栏留个品牌位，不然一片空白 -->
        <span v-if="isMobile" class="topbar-brand">
          <BrandMark :size="22" />
          <span>QBot</span>
        </span>

        <div class="topbar-right">
          <a class="help-link" href="/help/" target="_blank" rel="noopener" title="使用手册" aria-label="使用手册">
            <QuestionCircleOutlined />
            <span class="help-link-text">使用手册</span>
          </a>

          <a-dropdown placement="bottomRight">
            <button class="account">
              <span class="avatar">{{ initial }}</span>
              <span class="account-name">{{ authStore.user?.username }}</span>
              <DownOutlined class="account-caret" />
            </button>
            <template #overlay>
              <a-menu>
                <a-menu-item disabled>
                  <span class="meta">{{ roleLabel }} · {{ authStore.user?.username }}</span>
                </a-menu-item>
                <a-menu-divider />
                <a-menu-item v-if="authStore.isAdmin" @click="go('/admin')">
                  <SettingOutlined /> 管理后台
                </a-menu-item>
                <a-menu-item @click="handleLogout">
                  <LogoutOutlined /> 退出登录
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
        </div>
      </a-layout-header>

      <a-layout-content class="stage">
        <div class="stage-inner apple-page">
          <router-view />
        </div>
      </a-layout-content>
    </a-layout>
  </a-layout>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import BrandMark from '@/components/BrandMark.vue'
import NavMenu from '@/components/NavMenu.vue'
import { useBreakpoint } from '@/composables/useBreakpoint'
import {
  DownOutlined,
  LogoutOutlined,
  MenuFoldOutlined,
  MenuOutlined,
  MenuUnfoldOutlined,
  QuestionCircleOutlined,
  SettingOutlined,
} from '@ant-design/icons-vue'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const { isMobile } = useBreakpoint()

const collapsed = ref(false)
const navOpen = ref(false)
const selectedKeys = ref([route.meta.menu || route.path])

// 手机上切路由要顺手把抽屉收起来，否则会挡着新页面
watch(
  () => route.path,
  () => {
    selectedKeys.value = [route.meta.menu || route.path]
    navOpen.value = false
  },
)

const initial = computed(() => (authStore.user?.username || '?').slice(0, 1).toUpperCase())

const roleLabel = computed(() => {
  const map = { admin: '管理员', agent: '代理', user: '普通用户' }
  return map[authStore.user?.role] || '普通用户'
})

const go = (path) => {
  navOpen.value = false
  router.push(path)
}

const onNavigate = (path) => go(path)

const onToggleNav = () => {
  if (isMobile.value) {
    navOpen.value = !navOpen.value
  } else {
    collapsed.value = !collapsed.value
  }
}

const handleLogout = () => {
  authStore.logout()
  router.push('/login')
}
</script>

<style scoped>
.shell {
  min-height: 100vh;
  background: var(--apple-bg);
}

/* 内容列允许收缩（手机上尤其重要：宽表格/多列网格会把页面顶开） */
.shell :deep(> .ant-layout) {
  min-width: 0;
}

/* ---------------- 侧栏：白底 + 细右边线，不用阴影 ---------------- */
.apple-sider {
  background: var(--apple-surface-muted) !important;
  border-right: 1px solid var(--apple-border);
  position: sticky;
  top: 0;
  height: 100vh;
  overflow: auto;
}

.apple-sider :deep(.ant-layout-sider-children) {
  display: flex;
  flex-direction: column;
}

.brand {
  height: 64px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 18px;
  flex: none;
}

.brand--mini {
  justify-content: center;
  padding: 0;
}

.brand--drawer {
  height: 60px;
  padding: 0 16px;
  border-bottom: 1px solid var(--apple-border);
}

.brand-name {
  font-size: 17px;
  font-weight: 900;
  letter-spacing: -0.045em;
  color: var(--brand-text);
  line-height: 1;
}

.brand-divider {
  width: 1px;
  height: 15px;
  background: var(--brand-border);
  flex: none;
}

.brand-label {
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.02em;
  color: var(--brand-text-tertiary);
  white-space: nowrap;
}

/* ---------------- 顶栏：半透明毛玻璃 ---------------- */
.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  height: 56px;
  line-height: 56px;
  padding: 0 16px 0 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: rgba(255, 255, 255, 0.72);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  border-bottom: 1px solid var(--apple-border);
}

.topbar-brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: var(--brand-text);
}

.topbar-right {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.help-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 10px;
  border-radius: 10px;
  color: var(--apple-text-secondary);
  font-size: 13.5px;
  line-height: 1;
  text-decoration: none;
  transition: background 0.2s var(--apple-ease), color 0.2s var(--apple-ease);
}

.help-link:hover {
  background: rgba(0, 0, 0, 0.045);
  color: var(--brand-blue);
}

.collapse-btn,
.account {
  border: none;
  background: transparent;
  cursor: pointer;
  color: var(--apple-text-secondary);
  display: inline-flex;
  align-items: center;
  gap: 8px;
  border-radius: 10px;
  transition: background 0.2s var(--apple-ease), color 0.2s var(--apple-ease);
}

.collapse-btn {
  width: 34px;
  height: 34px;
  justify-content: center;
  font-size: 16px;
}

.collapse-btn:hover,
.account:hover {
  background: rgba(0, 0, 0, 0.045);
  color: var(--apple-text);
}

.account {
  padding: 4px 10px 4px 4px;
}

.avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--brand-blue-soft);
  color: var(--brand-blue);
  font-size: 12.5px;
  font-weight: 800;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.account-name {
  font-size: 13.5px;
  color: var(--apple-text);
  font-weight: 500;
}

.account-caret {
  font-size: 10px;
  color: var(--apple-text-tertiary);
}

.meta {
  color: var(--apple-text-tertiary);
  font-size: 12.5px;
}

/* ---------------- 内容区：灰底承载白色卡片 ---------------- */
.stage {
  background: var(--brand-bg);
  padding: 24px;
  min-height: calc(100vh - 56px);
  /* flex 子项默认 min-width:auto，里面一旦有宽内容就会把整页撑宽 */
  min-width: 0;
}

.stage-inner {
  max-width: 1320px;
  margin: 0 auto;
}

/* ---------------- 手机 ---------------- */
@media (max-width: 768px) {
  .topbar {
    height: 52px;
    line-height: 52px;
    padding: 0 10px;
  }

  .account-name,
  .help-link-text {
    display: none;
  }

  .help-link {
    padding: 0 8px;
    font-size: 16px;
  }

  .account {
    padding: 4px;
  }

  .stage {
    padding: 12px 12px calc(20px + env(safe-area-inset-bottom));
    min-height: calc(100vh - 52px);
  }
}
</style>
