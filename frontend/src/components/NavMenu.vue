<template>
  <a-menu
    :selected-keys="selected"
    mode="inline"
    :inline-collapsed="collapsed"
    class="nav-menu"
    @click="onClick"
  >
    <a-menu-item key="/workbench">
      <DashboardOutlined />
      <span>工作台</span>
    </a-menu-item>

    <a-menu-item key="/bots">
      <RobotOutlined />
      <span>我的机器人</span>
    </a-menu-item>

    <a-menu-item key="/chat">
      <CommentOutlined />
      <span>会话</span>
    </a-menu-item>

    <a-sub-menu key="ai">
      <template #title>
        <ThunderboltOutlined />
        <span>AI 对话</span>
      </template>
      <a-menu-item key="/ai">TokenDance 与对话</a-menu-item>
      <a-menu-item key="/ai/knowledge">知识库</a-menu-item>
      <a-menu-item key="/ai/knowledge/report">知识报表</a-menu-item>
      <a-menu-item key="/ai/knowledge/gaps">知识盲区</a-menu-item>
    </a-sub-menu>

    <a-sub-menu key="billing">
      <template #title>
        <WalletOutlined />
        <span>账户</span>
      </template>
      <a-menu-item key="/billing/plans">套餐与续费</a-menu-item>
      <a-menu-item key="/billing">钱包与充值</a-menu-item>
      <a-menu-item key="/billing/store">商城</a-menu-item>
      <a-menu-item key="/agent">代理中心</a-menu-item>
    </a-sub-menu>

    <a-sub-menu key="reply">
      <template #title>
        <MessageOutlined />
        <span>消息应答</span>
      </template>
      <a-menu-item key="/keywords">快捷回复</a-menu-item>
      <a-menu-item key="/keyword-filter">敏感词过滤</a-menu-item>
      <a-menu-item key="/ops/welcome">欢迎语与尾巴</a-menu-item>
      <a-menu-item key="/ops/presets">消息预设</a-menu-item>
      <a-menu-item key="/ops/schedule">定时消息</a-menu-item>
      <a-menu-item key="/ops/send-logs">发送日志</a-menu-item>
    </a-sub-menu>

    <a-sub-menu key="plugin">
      <template #title>
        <AppstoreOutlined />
        <span>插件</span>
      </template>
      <a-menu-item key="/plugins">插件市场</a-menu-item>
      <a-menu-item key="/plugins/mine">我的插件</a-menu-item>
      <a-menu-item key="/plugins/console">插件控制台</a-menu-item>
      <a-menu-item key="/developers">开发者中心</a-menu-item>
    </a-sub-menu>

    <a-sub-menu key="api">
      <template #title>
        <ApiOutlined />
        <span>自定义 API</span>
      </template>
      <a-menu-item key="/custom-api">出站密钥</a-menu-item>
      <a-menu-item key="/custom-api/inbound">入站转发</a-menu-item>
      <a-menu-item key="/custom-api/functions">在线函数</a-menu-item>
      <a-menu-item key="/custom-api/rules">API 规则</a-menu-item>
    </a-sub-menu>

    <a-menu-item v-if="isAdmin" key="/admin">
      <SettingOutlined />
      <span>管理后台</span>
    </a-menu-item>
  </a-menu>
</template>

<script setup>
/**
 * 侧栏导航：桌面塞进 Sider，手机塞进 Drawer，共用这一份，避免两套菜单写漂。
 */
import {
  ApiOutlined,
  AppstoreOutlined,
  CommentOutlined,
  DashboardOutlined,
  MessageOutlined,
  RobotOutlined,
  SettingOutlined,
  ThunderboltOutlined,
  WalletOutlined,
} from '@ant-design/icons-vue'

defineProps({
  selected: { type: Array, default: () => [] },
  collapsed: { type: Boolean, default: false },
  isAdmin: { type: Boolean, default: false },
})

const emit = defineEmits(['navigate'])

const onClick = ({ key }) => {
  if (String(key).startsWith('/')) emit('navigate', key)
}
</script>

<style scoped>
.nav-menu {
  border-inline-end: none !important;
  background: transparent;
}
</style>
