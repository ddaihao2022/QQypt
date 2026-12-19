<template>
  <a-layout class="shell">
    <a-layout-sider
      v-model:collapsed="collapsed"
      :trigger="null"
      collapsible
      :width="236"
      :collapsed-width="72"
      class="apple-sider"
      theme="light"
    >
      <div class="brand" :class="{ 'brand--mini': collapsed }">
        <BrandMark :size="30" tone="ink" label="QBot 管理后台" />
        <template v-if="!collapsed">
          <span class="brand-name">QBot</span>
          <span class="brand-label">管理后台</span>
        </template>
      </div>

      <a-menu v-model:selectedKeys="selectedKeys" mode="inline" :inline-collapsed="collapsed">
        <a-menu-item key="/admin/dashboard" @click="go('/admin/dashboard')">
          <DashboardOutlined />
          <span>仪表盘</span>
        </a-menu-item>
        <a-menu-item key="/admin/users" @click="go('/admin/users')">
          <UserOutlined />
          <span>用户管理</span>
        </a-menu-item>
        <a-menu-item key="/admin/bots" @click="go('/admin/bots')">
          <RobotOutlined />
          <span>机器人总览</span>
        </a-menu-item>
        <a-menu-item key="/admin/plugins" @click="go('/admin/plugins')">
          <AppstoreOutlined />
          <span>插件审核</span>
        </a-menu-item>
        <a-menu-item key="/admin/config" @click="go('/admin/config')">
          <SettingOutlined />
          <span>系统配置</span>
        </a-menu-item>
        <a-menu-item key="/admin/global-filters" @click="go('/admin/global-filters')">
          <FilterOutlined />
          <span>平台敏感词</span>
        </a-menu-item>
        <a-menu-item key="/admin/moderators" @click="go('/admin/moderators')">
          <SafetyOutlined />
          <span>管理员权限</span>
        </a-menu-item>
        <a-menu-item key="/admin/rankings" @click="go('/admin/rankings')">
          <BarChartOutlined />
          <span>排行榜</span>
        </a-menu-item>
        <a-menu-item key="/admin/login-logs" @click="go('/admin/login-logs')">
          <AuditOutlined />
          <span>登录与审计</span>
        </a-menu-item>
        <a-menu-item key="/admin/update-logs" @click="go('/admin/update-logs')">
          <HistoryOutlined />
          <span>更新日志</span>
        </a-menu-item>
        <a-menu-item key="/admin/api-keys" @click="go('/admin/api-keys')">
          <KeyOutlined />
          <span>密钥审核</span>
        </a-menu-item>
        <a-menu-item key="/admin/api-debug" @click="go('/admin/api-debug')">
          <BugOutlined />
          <span>API 调试</span>
        </a-menu-item>
        <a-menu-item key="/admin/billing" @click="go('/admin/billing')">
          <WalletOutlined />
          <span>资金管理</span>
        </a-menu-item>
        <a-menu-item key="/admin/agents" @click="go('/admin/agents')">
          <TeamOutlined />
          <span>代理与分成</span>
        </a-menu-item>
        <a-menu-item key="/admin/ai-audit" @click="go('/admin/ai-audit')">
          <FileSearchOutlined />
          <span>AI 内容审计</span>
        </a-menu-item>

        <a-menu-divider />
        <a-menu-item key="back" @click="go('/bots')">
          <ArrowLeftOutlined />
          <span>返回用户端</span>
        </a-menu-item>
      </a-menu>
    </a-layout-sider>

    <a-layout>
      <a-layout-header class="topbar">
        <button class="collapse-btn" @click="collapsed = !collapsed" :aria-label="collapsed ? '展开' : '收起'">
          <component :is="collapsed ? MenuUnfoldOutlined : MenuFoldOutlined" />
        </button>

        <div class="topbar-right">
          <a class="help-link" href="/help/" target="_blank" rel="noopener" title="使用手册" aria-label="使用手册">
            <QuestionCircleOutlined />
            <span>使用手册</span>
          </a>
          <div class="account">
            <span class="badge">管理员</span>
            <span class="account-name">{{ authStore.user?.username }}</span>
          </div>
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
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import BrandMark from '@/components/BrandMark.vue'
import {
  AppstoreOutlined,
  ArrowLeftOutlined,
  AuditOutlined,
  BarChartOutlined,
  BugOutlined,
  DashboardOutlined,
  FileSearchOutlined,
  FilterOutlined,
  HistoryOutlined,
  KeyOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  QuestionCircleOutlined,
  RobotOutlined,
  SafetyOutlined,
  SettingOutlined,
  TeamOutlined,
  UserOutlined,
  WalletOutlined,
} from '@ant-design/icons-vue'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

const collapsed = ref(false)
const selectedKeys = ref([route.path])

watch(
  () => route.path,
  () => {
    selectedKeys.value = [route.path]
  },
)

const go = (path) => router.push(path)
</script>

<style scoped>
.shell {
  min-height: 100vh;
  background: var(--apple-bg);
}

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
}

.brand--mini {
  justify-content: center;
  padding: 0;
}

.brand-name {
  font-size: 17px;
  font-weight: 900;
  letter-spacing: -0.045em;
  color: var(--brand-text);
  line-height: 1;
}

/* 管理后台的牌子用荧光绿，和用户端的蓝色 mark 区分开 */
.brand-label {
  margin-left: 2px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--brand-lime);
  color: var(--brand-ink);
  font-size: 10.5px;
  font-weight: 800;
  letter-spacing: 0.02em;
  white-space: nowrap;
}

.apple-sider :deep(.ant-menu) {
  padding: 4px 0 16px;
}

.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  height: 56px;
  line-height: 56px;
  padding: 0 20px 0 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: rgba(255, 255, 255, 0.72);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  border-bottom: 1px solid var(--apple-border);
}

.collapse-btn {
  border: none;
  background: transparent;
  cursor: pointer;
  color: var(--apple-text-secondary);
  width: 34px;
  height: 34px;
  border-radius: 10px;
  font-size: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: background 0.2s var(--apple-ease), color 0.2s var(--apple-ease);
}

.collapse-btn:hover {
  background: rgba(0, 0, 0, 0.045);
  color: var(--apple-text);
}

.topbar-right {
  display: inline-flex;
  align-items: center;
  gap: 10px;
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

.account {
  display: flex;
  align-items: center;
  gap: 8px;
}

.badge {
  background: #ffece8;
  color: #d4380d;
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 980px;
  letter-spacing: 0.01em;
}

.account-name {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--apple-text);
}

.stage {
  background: var(--apple-bg);
  padding: 22px;
  min-height: calc(100vh - 56px);
}

.stage-inner {
  max-width: 1280px;
  margin: 0 auto;
}

@media (max-width: 720px) {
  .stage {
    padding: 14px;
  }
}
</style>
