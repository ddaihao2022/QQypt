import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const routes = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/Login.vue'),
    meta: { requiresAuth: false },
  },
  {
    path: '/forgot-password',
    name: 'ForgotPassword',
    component: () => import('@/views/ForgotPassword.vue'),
    meta: { requiresAuth: false },
  },
  {
    path: '/',
    component: () => import('@/layouts/MainLayout.vue'),
    meta: { requiresAuth: true },
    children: [
      { path: '', redirect: '/workbench' },
      {
        path: 'workbench',
        name: 'Workbench',
        component: () => import('@/views/workbench/Workbench.vue'),
        meta: { menu: '/workbench' },
      },
      {
        path: 'bots',
        name: 'BotList',
        component: () => import('@/views/bots/BotList.vue'),
        meta: { menu: '/bots' },
      },
      {
        path: 'bots/quick',
        name: 'QuickAdd',
        component: () => import('@/views/bots/QuickAdd.vue'),
        meta: { menu: '/bots' },
      },
      {
        path: 'bots/add',
        name: 'AddBot',
        component: () => import('@/views/bots/AddBot.vue'),
        meta: { menu: '/bots' },
      },
      {
        path: 'bots/:id/ai',
        name: 'BotAI',
        component: () => import('@/views/bots/BotAI.vue'),
        props: true,
        meta: { menu: '/bots' },
      },
      {
        path: 'bots/:id',
        name: 'BotDetail',
        component: () => import('@/views/bots/BotDetail.vue'),
        props: true,
        meta: { menu: '/bots' },
      },
      {
        path: 'chat',
        name: 'Chat',
        component: () => import('@/views/chat/Chat.vue'),
        meta: { menu: '/chat' },
      },
      {
        path: 'ai',
        name: 'AIChat',
        component: () => import('@/views/ai/AIChatIndex.vue'),
        meta: { menu: '/ai' },
      },
      {
        path: 'ai/knowledge',
        name: 'AIKnowledge',
        component: () => import('@/views/ai/AIKnowledge.vue'),
        meta: { menu: '/ai/knowledge' },
      },
      {
        path: 'ai/knowledge/report',
        name: 'AIKnowledgeReport',
        component: () => import('@/views/ai/AIKnowledgeReport.vue'),
        meta: { menu: '/ai/knowledge/report' },
      },
      {
        path: 'ai/knowledge/gaps',
        name: 'AIKnowledgeGaps',
        component: () => import('@/views/ai/AIKnowledgeGaps.vue'),
        meta: { menu: '/ai/knowledge/gaps' },
      },
      {
        path: 'billing/plans',
        name: 'Plans',
        component: () => import('@/views/billing/Plans.vue'),
        meta: { menu: '/billing/plans' },
      },
      {
        path: 'billing',
        name: 'Wallet',
        component: () => import('@/views/billing/Wallet.vue'),
        meta: { menu: '/billing' },
      },
      {
        path: 'billing/store',
        name: 'Store',
        component: () => import('@/views/billing/Store.vue'),
        meta: { menu: '/billing/store' },
      },
      {
        path: 'billing/ai',
        name: 'AIQuota',
        // AI 额度购买已由 TokenDance OAuth 账号连接替代；旧书签回到 AI 总览
        redirect: '/ai',
      },
      {
        path: 'agent',
        name: 'AgentCenter',
        component: () => import('@/views/agent/Agent.vue'),
        meta: { menu: '/agent' },
      },
      {
        path: 'keywords',
        name: 'Keywords',
        component: () => import('@/views/keywords/KeywordList.vue'),
        meta: { menu: '/keywords' },
      },
      {
        path: 'keyword-filter',
        name: 'KeywordFilter',
        component: () => import('@/views/keywords/KeywordFilter.vue'),
        meta: { menu: '/keyword-filter' },
      },
      {
        path: 'developers',
        name: 'DeveloperHub',
        component: () => import('@/views/developers/DeveloperHub.vue'),
        meta: { menu: '/developers' },
      },
      {
        path: 'plugins',
        name: 'PluginMarket',
        component: () => import('@/views/plugins/PluginMarket.vue'),
        meta: { menu: '/plugins' },
      },
      {
        path: 'plugins/mine',
        name: 'MyPlugins',
        component: () => import('@/views/plugins/MyPlugins.vue'),
        meta: { menu: '/plugins/mine' },
      },
      {
        path: 'plugins/console',
        name: 'PluginConsole',
        component: () => import('@/views/plugins/PluginConsole.vue'),
        meta: { menu: '/plugins/console' },
      },
      {
        path: 'custom-api',
        name: 'ApiKeys',
        component: () => import('@/views/customapi/ApiKeys.vue'),
        meta: { menu: '/custom-api' },
      },
      {
        path: 'custom-api/inbound',
        name: 'Inbound',
        component: () => import('@/views/customapi/Inbound.vue'),
        meta: { menu: '/custom-api/inbound' },
      },
      {
        path: 'custom-api/functions',
        name: 'Functions',
        component: () => import('@/views/customapi/Functions.vue'),
        meta: { menu: '/custom-api/functions' },
      },
      {
        path: 'custom-api/rules',
        name: 'customapi-rules',
        component: () => import('@/views/customapi/ApiRules.vue'),
        meta: { menu: '/custom-api/rules' },
      },
      {
        path: 'ops/welcome',
        name: 'WelcomeTail',
        component: () => import('@/views/ops/Welcome.vue'),
        meta: { menu: '/ops/welcome' },
      },
      {
        path: 'ops/send-logs',
        name: 'SendLogs',
        component: () => import('@/views/ops/SendLogs.vue'),
        meta: { menu: '/ops/send-logs' },
      },
      {
        path: 'ops/presets',
        name: 'Presets',
        component: () => import('@/views/ops/Presets.vue'),
        meta: { menu: '/ops/presets' },
      },
      {
        path: 'ops/schedule',
        name: 'Schedule',
        component: () => import('@/views/ops/Schedule.vue'),
        meta: { menu: '/ops/schedule' },
      },
    ],
  },
  {
    path: '/admin',
    component: () => import('@/layouts/AdminLayout.vue'),
    meta: { requiresAuth: true, requiresAdmin: true },
    children: [
      { path: '', redirect: '/admin/dashboard' },
      {
        path: 'dashboard',
        name: 'AdminDashboard',
        component: () => import('@/views/admin/Dashboard.vue'),
      },
      {
        path: 'users',
        name: 'AdminUsers',
        component: () => import('@/views/admin/Users.vue'),
      },
      {
        path: 'bots',
        name: 'AdminBots',
        component: () => import('@/views/admin/Bots.vue'),
      },
      {
        path: 'plugins',
        name: 'AdminPlugins',
        component: () => import('@/views/admin/Plugins.vue'),
      },
      {
        path: 'config',
        name: 'AdminConfig',
        component: () => import('@/views/admin/Config.vue'),
      },
      {
        path: 'global-filters',
        name: 'AdminGlobalFilters',
        component: () => import('@/views/admin/GlobalFilters.vue'),
      },
      {
        path: 'moderators',
        name: 'AdminModerators',
        component: () => import('@/views/admin/Moderators.vue'),
      },
      {
        path: 'login-logs',
        name: 'AdminLoginLogs',
        component: () => import('@/views/admin/LoginLogs.vue'),
      },
      {
        path: 'update-logs',
        name: 'AdminUpdateLogs',
        component: () => import('@/views/admin/UpdateLogs.vue'),
      },
      {
        path: 'rankings',
        name: 'AdminRankings',
        component: () => import('@/views/admin/Rankings.vue'),
      },
      {
        path: 'api-keys',
        name: 'AdminApiKeys',
        component: () => import('@/views/admin/ApiKeysReview.vue'),
      },
      {
        path: 'api-debug',
        name: 'AdminApiDebug',
        component: () => import('@/views/admin/ApiDebug.vue'),
      },
      {
        path: 'billing',
        name: 'AdminBilling',
        component: () => import('@/views/admin/Billing.vue'),
      },
      {
        path: 'ai-audit',
        name: 'AdminAIAudit',
        component: () => import('@/views/admin/AIAudit.vue'),
      },
      {
        path: 'agents',
        name: 'AdminAgents',
        component: () => import('@/views/admin/Agents.vue'),
      },
    ],
  },
  // 代理邀请链接是 /register?invite=CODE：登录页的注册表单就能承接。
  // 这里必须保住 query，否则邀请码会被「未登录 → /login」的守卫吃掉。
  {
    path: '/register',
    redirect: (to) => ({ path: '/login', query: to.query }),
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach((to, _from, next) => {
  const authStore = useAuthStore()

  // 邮件里的重置链接是 /login?reset_token=xxx，落到找回密码页去设置新密码
  if (to.path === '/login' && typeof to.query.reset_token === 'string' && to.query.reset_token) {
    next({ path: '/forgot-password', query: { reset_token: to.query.reset_token } })
    return
  }
  if (to.meta.requiresAuth && !authStore.isAuthenticated) {
    next({ path: '/login', query: { redirect: to.fullPath } })
    return
  }
  if (to.meta.requiresAdmin && authStore.user?.role !== 'admin') {
    next('/bots')
    return
  }
  if (to.path === '/login' && authStore.isAuthenticated) {
    next('/bots')
    return
  }
  next()
})

export default router
