import api from './index'

// 插件：市场浏览、上传（zip 自动读 manifest）、安装到机器人、配置
export const pluginsApi = {
  market(params) {
    return api.get('/v1/plugins/market', { params })
  },

  detail(id) {
    return api.get(`/v1/plugins/market/${id}`)
  },

  // 上传插件包（zip，含 manifest.json）
  upload(file) {
    const form = new FormData()
    form.append('file', file)
    return api.post('/v1/plugins/upload', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },

  // 提交审核
  submitReview(id) {
    return api.post(`/v1/plugins/${id}/review`)
  },

  // 我开发的插件
  myPlugins() {
    return api.get('/v1/plugins/my')
  },

  installed(botId) {
    return api.get('/v1/plugins/installed', { params: { bot_id: botId } })
  },

  install(botId, pluginId) {
    return api.post('/v1/plugins/install', { bot_id: botId, plugin_id: pluginId })
  },

  updateInstall(installId, data) {
    return api.patch(`/v1/plugins/installed/${installId}`, data)
  },

  // 按 manifest 的 x-options 拉某个配置项的候选值
  // （典型场景：填完 API Key，自动拉这家站点的模型列表给人挑）
  options(pluginId, field, config) {
    return api.post(`/v1/plugins/${pluginId}/options`, { field, config })
  },

  uninstall(installId) {
    return api.delete(`/v1/plugins/installed/${installId}`)
  },

  // 三种运行时的说明，前端用来展示
  runtimes() {
    return api.get('/v1/plugins/runtimes')
  },

  // ---------------- 评分 ----------------
  // 汇总：平均分 + 1-5 星分布 + 最新 20 条评论
  ratings(pluginId) {
    return api.get(`/v1/plugins/${pluginId}/ratings`)
  },

  // 打分 / 改分（一人一插件只留一条）
  rate(pluginId, data) {
    return api.post(`/v1/plugins/${pluginId}/ratings`, data)
  },

  // 撤回自己的评分
  unrate(pluginId) {
    return api.delete(`/v1/plugins/${pluginId}/ratings`)
  },

  // 我给过的全部评分（含插件名）
  myRatings() {
    return api.get('/v1/plugins/ratings/mine')
  },

  // ---------------- 反馈 ----------------
  // 提反馈（需已安装该插件）
  createFeedback(data) {
    return api.post('/v1/plugins/feedbacks', data)
  },

  // 作者视角：我的插件收到的反馈，params 可带 plugin_id
  feedbacks(params) {
    return api.get('/v1/plugins/feedbacks', { params })
  },

  // 作者回复，回复完自动 resolved
  replyFeedback(id, reply) {
    return api.patch(`/v1/plugins/feedbacks/${id}`, { reply })
  },
}
