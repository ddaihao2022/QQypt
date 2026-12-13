import api from './index'

// 工作台大屏：一次请求拿全部汇总数字（机器人 / 规则 / 插件 / 近 7 日收发）
export const workbenchApi = {
  summary() {
    return api.get('/v1/workbench')
  },
}
