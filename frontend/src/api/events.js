import api from './index'

// 开放平台事件目录与 intents 选项（静态元数据）
export const eventsApi = {
  // 全部事件：{ total, categories, events[] }
  catalog() {
    return api.get('/v1/events/catalog')
  },
  // 能力位：{ default_intents, options[] }
  intents() {
    return api.get('/v1/events/intents')
  },
}
