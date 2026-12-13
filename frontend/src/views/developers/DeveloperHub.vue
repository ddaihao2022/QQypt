<template>
  <div class="dev-hub">
    <PageHeader
      title="开发者中心"
      subtitle="写一个插件，让所有机器人用它：SDK、manifest 规范、运行限制、发布与分成，一页看完"
    >
      <template #extra>
        <a-button type="primary" @click="downloadSdk">
          <DownloadOutlined /> 下载 SDK v{{ data.sdk_version }}
        </a-button>
        <a-button @click="go('/plugins/mine')">上传插件</a-button>
      </template>
    </PageHeader>

    <a-spin :spinning="loading">
      <!-- 概览 -->
      <section class="hero">
        <div class="hero-copy">
          <div class="hero-eyebrow">Community Plugins</div>
          <h2 class="hero-title">用 Python 写插件，<br />不用起服务、不用管签名</h2>
          <p class="hero-desc">
            平台负责回调、验签、连接、重试；你只写「收到消息 → 返回什么」。
            插件跑在隔离子进程里，通过 stdio 与平台通信，`import ypt_plugin` 即可用。
          </p>
          <div class="hero-stats">
            <div class="stat">
              <span class="num">{{ data.market.online }}</span>
              <span class="label">市场上架</span>
            </div>
            <div class="stat">
              <span class="num">{{ data.market.total }}</span>
              <span class="label">插件总数</span>
            </div>
            <div class="stat">
              <span class="num">{{ Math.round(data.revenue_share * 100) }}%</span>
              <span class="label">作者分成</span>
            </div>
          </div>
        </div>
        <div class="hero-code">
          <div class="code-head">
            <span class="dot r" /><span class="dot y" /><span class="dot g" />
            <span class="file">main.py</span>
            <button class="copy" @click="copy(minimalCode)">复制</button>
          </div>
          <pre class="code"><code>{{ minimalCode }}</code></pre>
        </div>
      </section>

      <!-- 三步 -->
      <section class="steps">
        <article v-for="(step, idx) in steps" :key="step.title" class="step">
          <div class="step-no">{{ idx + 1 }}</div>
          <div class="step-body">
            <div class="step-title">{{ step.title }}</div>
            <div class="step-desc">{{ step.desc }}</div>
            <div v-if="step.code" class="step-code">
              <pre><code>{{ step.code }}</code></pre>
              <button class="copy sm" @click="copy(step.code)">复制</button>
            </div>
          </div>
        </article>
      </section>

      <!-- SDK -->
      <div class="grid-2">
        <section class="panel">
          <div class="panel-head">
            <span class="panel-title">SDK 能做什么</span>
            <a class="panel-link" @click="downloadSdk">下载 / 看源码</a>
          </div>
          <table class="kv">
            <tbody>
              <tr v-for="row in sdkRows" :key="row.name">
                <td class="k"><code>{{ row.name }}</code></td>
                <td class="v">{{ row.desc }}</td>
              </tr>
            </tbody>
          </table>
          <p class="note">
            本地开发也可以 <code>pip install -e sdk/python</code>，然后用
            <code>python main.py</code> 跑一遍：它会从 stdin 读一行 JSON、把回复打到 stdout。
          </p>
        </section>

        <section class="panel">
          <div class="panel-head"><span class="panel-title">匹配优先级</span></div>
          <ol class="prio">
            <li><code>@app.on_command("/ping")</code><span>命令前缀，大小写不敏感</span></li>
            <li><code>@app.on_keyword("天气")</code><span>正文包含关键词</span></li>
            <li><code>@app.on_event("C2C_MESSAGE_CREATE")</code><span>按 QQ 事件类型</span></li>
            <li><code>@app.on_test</code><span>平台「发测试消息」时触发</span></li>
            <li><code>@app.on_message</code><span>兜底：所有消息</span></li>
          </ol>
          <p class="note">
            先注册的胜出；返回 <code>None</code> 表示「我不处理」，平台会继续找下一个插件 / 在线函数。
            处理器可以是 <code>async def</code>，平台会 await。
          </p>
        </section>
      </div>

      <!-- Message / 回复 -->
      <div class="grid-2">
        <section class="panel">
          <div class="panel-head"><span class="panel-title">拿到的消息 <code>msg</code></span></div>
          <table class="kv">
            <tbody>
              <tr v-for="row in msgRows" :key="row.name">
                <td class="k"><code>{{ row.name }}</code></td>
                <td class="v">{{ row.desc }}</td>
              </tr>
            </tbody>
          </table>
        </section>

        <section class="panel">
          <div class="panel-head"><span class="panel-title">能返回什么</span></div>
          <table class="kv">
            <tbody>
              <tr v-for="row in replyRows" :key="row.name">
                <td class="k"><code>{{ row.name }}</code></td>
                <td class="v">{{ row.desc }}</td>
              </tr>
            </tbody>
          </table>
          <p class="note">
            <code>ctx.config.get("key", 默认值)</code> 读用户在平台填的配置；
            <code>ctx.log("...")</code> 写平台插件控制台（别 print 到 stdout，那是协议通道）。
          </p>
        </section>
      </div>

      <!-- manifest -->
      <section class="panel">
        <div class="panel-head">
          <span class="panel-title">manifest.json 字段</span>
          <a class="panel-link" :href="data.sdk.schema" target="_blank" rel="noopener">
            JSON Schema（IDE 校验用）
          </a>
        </div>
        <div class="table-wrap">
          <table class="fields">
            <thead>
              <tr>
                <th>字段</th>
                <th>必填</th>
                <th>类型</th>
                <th>说明</th>
                <th>示例</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="field in data.manifest.fields" :key="field.name">
                <td><code>{{ field.name }}</code></td>
                <td>
                  <a-tag :color="field.required ? 'red' : 'default'" class="tag">
                    {{ field.required ? '必填' : '可选' }}
                  </a-tag>
                </td>
                <td class="mono-sm">{{ field.type }}</td>
                <td>{{ field.desc }}</td>
                <td class="mono-sm">{{ formatExample(field.example) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- 运行时 -->
      <div class="grid-2">
        <section class="panel">
          <div class="panel-head"><span class="panel-title">跑在哪里 / 限制</span></div>
          <div class="limits">
            <div class="limit">
              <span class="limit-num">{{ data.limits.timeout_seconds }}s</span>
              <span class="limit-label">单次调用超时</span>
            </div>
            <div class="limit">
              <span class="limit-num">{{ data.limits.memory_mb }}MB</span>
              <span class="limit-label">内存上限</span>
            </div>
            <div class="limit">
              <span class="limit-num">{{ Math.round(data.limits.idle_recycle_seconds / 60) }}min</span>
              <span class="limit-label">闲置回收</span>
            </div>
            <div class="limit">
              <span class="limit-num">{{ data.limits.max_zip_mb }}MB</span>
              <span class="limit-label">zip 上限</span>
            </div>
          </div>
          <table class="kv">
            <tbody>
              <tr>
                <td class="k"><code>process</code></td>
                <td class="v">默认。平台拉起 <code>entry</code> 子进程，stdin/stdout 传 JSON，stderr 进控制台日志</td>
              </tr>
              <tr>
                <td class="k"><code>http</code></td>
                <td class="v">你自己部署 HTTP 服务，平台把事件 POST 过去（适合已有后端）</td>
              </tr>
              <tr>
                <td class="k"><code>container</code></td>
                <td class="v">容器化运行，适合带系统依赖的插件（需平台开启）</td>
              </tr>
            </tbody>
          </table>
        </section>

        <section class="panel">
          <div class="panel-head"><span class="panel-title">发布与分成</span></div>
          <ol class="flow">
            <li><span class="flow-dot" /><div><strong>打包</strong>：zip 根目录放 manifest.json 与入口文件</div></li>
            <li><span class="flow-dot" /><div><strong>上传</strong>：「我的插件 → 上传」，平台校验 manifest 与目录结构</div></li>
            <li><span class="flow-dot" /><div><strong>审核</strong>：点「提交审核」，通过后进入市场</div></li>
            <li><span class="flow-dot" /><div><strong>自测</strong>：「插件控制台」发测试消息，看 stdout/stderr 与延迟</div></li>
            <li><span class="flow-dot" /><div><strong>收益</strong>：每笔插件订单按 {{ Math.round(data.revenue_share * 100) }}% 计入作者余额</div></li>
          </ol>
          <p class="note">
            定价策略自己定；调价只影响新订单。退款由平台处理，分成按实际成交结算。
          </p>
        </section>
      </div>

      <!-- FAQ -->
      <section class="panel">
        <div class="panel-head"><span class="panel-title">常见问题</span></div>
        <a-collapse ghost>
          <a-collapse-panel v-for="item in faq" :key="item.q" :header="item.q">
            <div class="faq-a" v-html="item.a" />
          </a-collapse-panel>
        </a-collapse>
      </section>

      <!-- 底部动作 -->
      <section class="cta">
        <div>
          <div class="cta-title">写好了？直接传上来</div>
          <div class="cta-desc">支持 zip（manifest.json + 入口文件），上传后可以先用控制台自测，再提交审核。</div>
        </div>
        <a-space wrap>
          <a-button type="primary" size="large" @click="go('/plugins/mine')">上传插件</a-button>
          <a-button size="large" @click="go('/plugins/console')">插件控制台</a-button>
          <a-button size="large" @click="downloadSdk">下载 SDK</a-button>
        </a-space>
      </section>
    </a-spin>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { DownloadOutlined } from '@ant-design/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import api from '@/api/index'

const router = useRouter()
const loading = ref(false)
const data = ref({
  sdk_version: '1.0.0',
  limits: {
    timeout_seconds: 30,
    memory_mb: 256,
    idle_recycle_seconds: 600,
    max_zip_mb: 20,
  },
  market: { total: 0, online: 0, mine: 0 },
  revenue_share: 0.7,
  manifest: { required: [], fields: [] },
  sdk: { download: '/api/v1/developers/sdk.zip', schema: '/api/v1/developers/manifest.schema.json' },
})

const go = (path) => router.push(path)

const minimalCode = `from ypt_plugin import Plugin, text, markdown

app = Plugin(name="天气", version="1.0.0")

@app.on_command("/ping")
def ping(msg, ctx):
    return text("pong")

@app.on_keyword("天气")
def weather(msg, ctx):
    city = ctx.config.get("default_city", "北京")
    return markdown(f"**{city}** 今天晴，25℃，适合出门。")

@app.on_error
def on_error(exc, msg, ctx):
    ctx.log(f"处理器出错：{exc}", level="error")
    return text("出了点小问题，稍后再试～")

app.run()`

const steps = [
  {
    title: '准备目录',
    desc: '一个插件就是一个文件夹：manifest.json + 入口文件，依赖第三方库写进 requirements.txt。',
    code: `weather-bot/
├── manifest.json
├── main.py
└── requirements.txt   # 可选，平台会 pip install`,
  },
  {
    title: '写 manifest.json',
    desc: '至少要有 id / name / version / entry 四个字段；config_schema 决定平台给用户渲染什么配置表单。',
    code: `{
  "id": "weather-bot",
  "name": "天气查询",
  "version": "1.0.0",
  "entry": "main.py",
  "runtime": "process",
  "description": "输入城市名返回天气",
  "triggers": { "commands": ["/weather"], "category": "tool" },
  "config_schema": {
    "type": "object",
    "properties": {
      "default_city": { "type": "string", "title": "默认城市", "default": "北京" }
    }
  }
}`,
  },
  {
    title: '写入口文件并上传',
    desc: '用 SDK 注册处理器，app.run() 进入 stdio 循环；然后「我的插件 → 上传」打包好的 zip。',
    code: `# main.py 见右侧示例；打包
zip -r weather-bot.zip weather-bot/`,
  },
]

const sdkRows = [
  { name: 'Plugin', desc: '注册处理器与运行 stdio 循环，支持同步/异步处理器' },
  { name: 'text / markdown', desc: '普通文本、Markdown（可挂键盘按钮）' },
  { name: 'keyboard / button', desc: '生成按钮行，配合 markdown 使用' },
  { name: 'card / ark', desc: 'QQ 卡片与 ark 模板消息' },
  { name: 'Message', desc: '把事件包一层：content / scene / author / msg_id 等' },
  { name: 'Context', desc: 'bot 信息、插件配置（config）、日志（log）' },
]

const msgRows = [
  { name: 'msg.content', desc: '用户发的文本（非文本消息可能为空）' },
  { name: 'msg.scene', desc: 'group / c2c / channel' },
  { name: 'msg.event_type', desc: '如 GROUP_AT_MESSAGE_CREATE、C2C_MESSAGE_CREATE' },
  { name: 'msg.author', desc: '发送者昵称' },
  { name: 'msg.msg_id', desc: '消息 id（被动回复要用到）' },
  { name: 'msg.is_group / is_c2c', desc: '场景快捷判断' },
  { name: 'ctx.appid / ctx.bot_name', desc: '当前机器人信息' },
  { name: 'ctx.config.get(key, default)', desc: '读用户配置，支持 type=int/bool 转换' },
]

const replyRows = [
  { name: 'text("...")', desc: '纯文本回复' },
  { name: 'markdown("...", keyboard(...))', desc: 'Markdown + 按钮' },
  { name: 'card({...})', desc: 'QQ 卡片消息' },
  { name: 'ark({...})', desc: 'ark 模板消息' },
  { name: 'media(file_info)', desc: '富媒体（图片/文件）' },
  { name: 'None', desc: '不回复，交给下一个插件 / 在线函数' },
]

const faq = computed(() => [
  {
    q: '上传报「manifest.json 不合法」怎么办？',
    a: '常见原因：JSON 语法错（多余逗号）、<code>id</code> 用了大写或中文、缺 <code>entry</code>。页面右上角的 JSON Schema 可以直接丢进 VS Code / JetBrains 里做校验。',
  },
  {
    q: '插件收到了消息，但机器人没回复？',
    a: '依次确认：① 处理器返回值不是 <code>None</code>；② 事件类型被机器人订阅（详情页「事件订阅」）；③ 单条消息被动回复次数已用尽（平台默认 5 次）；④ 套餐本月发送额度是否用尽。事件列表的「原因」列会写清楚。',
  },
  {
    q: '为什么不能在插件里 print()？',
    a: 'stdout 是平台与插件的协议通道（一行一个 JSON），<code>print</code> 会污染协议导致解析失败。日志请用 <code>ctx.log()</code> / <code>log()</code>，它写 stderr，平台会收进「插件控制台」。',
  },
  {
    q: '能用第三方库吗？',
    a: '可以。把依赖写进 <code>requirements.txt</code>，平台构建插件运行环境时安装。带系统级依赖（如 ffmpeg、浏览器内核）建议改用 <code>container</code> 运行时。',
  },
  {
    q: '插件的状态存在哪？',
    a: '插件进程是「闲置回收」的（默认 10 分钟），不要依赖进程内存做持久状态。需要保存就用平台的配置（用户填）或自己的外部存储（数据库 / Redis）。',
  },
  {
    q: '分成怎么结算？',
    a: `每笔插件订单按作者分成比例（当前 ${Math.round((data.value.revenue_share || 0.7) * 100)}%）实时计入作者余额，可以提现到站内余额用于购买其他服务。退款订单会冲回分成。`,
  },
])

const downloadSdk = async () => {
  try {
    const res = await api.get('/v1/developers/sdk.zip', { responseType: 'blob' })
    const url = URL.createObjectURL(new Blob([res.data]))
    const a = document.createElement('a')
    a.href = url
    a.download = `qbot-plugin-sdk-${data.value.sdk_version}.zip`
    a.click()
    URL.revokeObjectURL(url)
  } catch (e) {
    message.error('下载失败，请稍后重试')
  }
}

const copy = async (text) => {
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制')
  } catch (e) {
    message.warning('浏览器不允许复制，请手动选中')
  }
}

const formatExample = (value) => {
  if (value === undefined || value === null) return '-'
  if (typeof value === 'string') return value
  return JSON.stringify(value)
}

const load = async () => {
  loading.value = true
  try {
    const { data: res } = await api.get('/v1/developers/overview')
    if (res) data.value = res
  } catch (e) {
    /* 拦截器统一提示 */
  } finally {
    loading.value = false
  }

}

onMounted(load)
</script>

<style scoped>
.dev-hub {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* hero */
.hero {
  display: grid;
  grid-template-columns: 1.05fr 1fr;
  gap: 24px;
  padding: 26px 28px;
  border-radius: 20px;
  background:
    radial-gradient(120% 160% at 90% -20%, rgba(201, 255, 61, 0.18) 0%, transparent 60%),
    linear-gradient(120deg, #0b1a33 0%, #10233f 60%, #16324f 100%);
  color: #fff;
  align-items: center;
}
.hero-eyebrow {
  font-size: 11.5px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--brand-lime);
  font-weight: 800;
}
.hero-title {
  margin: 10px 0 10px;
  color: #ffffff;
  font-size: 27px;
  line-height: 1.25;
  font-weight: 900;
  letter-spacing: -0.02em;
}
.hero-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.75;
  color: rgba(255, 255, 255, 0.72);
  max-width: 520px;
}
.hero-stats {
  display: flex;
  gap: 28px;
  margin-top: 18px;
}
.hero-stats .num {
  display: block;
  font-size: 24px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}
.hero-stats .label {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.6);
}

.hero-code {
  border-radius: 14px;
  background: rgba(0, 0, 0, 0.32);
  border: 1px solid rgba(255, 255, 255, 0.12);
  overflow: hidden;
}
.code-head {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 12px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.1);
}
.code-head .dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
.dot.r {
  background: #ff5f57;
}
.dot.y {
  background: #febc2e;
}
.dot.g {
  background: #28c840;
}
.code-head .file {
  margin-left: 8px;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.6);
  font-family: var(--mono, monospace);
}
.copy {
  margin-left: auto;
  border: 1px solid rgba(255, 255, 255, 0.2);
  background: transparent;
  color: rgba(255, 255, 255, 0.75);
  font-size: 11.5px;
  padding: 2px 10px;
  border-radius: 99px;
  cursor: pointer;
}
.copy:hover {
  color: #fff;
  border-color: rgba(255, 255, 255, 0.5);
}
.code code {
  background: transparent;
  padding: 0;
  border-radius: 0;
  color: inherit;
  font-size: inherit;
}
.code {
  margin: 0;
  padding: 14px 16px;
  font-size: 12px;
  line-height: 1.75;
  color: #d7e3f4;
  overflow-x: auto;
  font-family: var(--mono, ui-monospace, Consolas, monospace);
}

/* steps */
.steps {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
}
.step {
  display: flex;
  gap: 12px;
  padding: 18px;
  border-radius: 16px;
  border: 1px solid var(--brand-border);
  background: var(--brand-surface);
}
.step-no {
  width: 26px;
  height: 26px;
  border-radius: 8px;
  background: var(--brand-blue-soft);
  color: var(--brand-blue);
  font-weight: 800;
  font-size: 13px;
  display: grid;
  place-items: center;
  flex: none;
}
.step-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--brand-text);
}
.step-desc {
  margin-top: 4px;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--brand-text-secondary);
}
.step-code {
  position: relative;
  margin-top: 10px;
}
.step-code pre code {
  background: transparent;
  padding: 0;
  color: inherit;
  font-size: inherit;
}
.step-code pre {
  margin: 0;
  padding: 10px 12px;
  background: var(--brand-surface-muted);
  border: 1px solid var(--brand-border-soft);
  border-radius: 10px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--brand-text-secondary);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-family: var(--mono, ui-monospace, Consolas, monospace);
}
.copy.sm {
  position: absolute;
  top: 6px;
  right: 6px;
  border-color: var(--brand-border);
  color: var(--brand-text-tertiary);
}
.copy.sm:hover {
  color: var(--brand-blue);
  border-color: var(--brand-blue);
}

/* panels */
.grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
.panel {
  padding: 18px 20px;
  border-radius: 16px;
  border: 1px solid var(--brand-border);
  background: var(--brand-surface);
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}
.panel-title {
  font-size: 14.5px;
  font-weight: 700;
  color: var(--brand-text);
}
.panel-link {
  font-size: 12.5px;
  color: var(--brand-blue);
  cursor: pointer;
}
.kv {
  width: 100%;
  border-collapse: collapse;
}
.kv td {
  padding: 7px 0;
  border-bottom: 1px dashed var(--brand-border-soft);
  font-size: 12.5px;
  vertical-align: top;
}
.kv tr:last-child td {
  border-bottom: none;
}
.kv .k {
  width: 44%;
  padding-right: 12px;
  color: var(--brand-text);
}
.kv .v {
  color: var(--brand-text-secondary);
  line-height: 1.6;
}
code {
  font-family: var(--mono, ui-monospace, Consolas, monospace);
  background: var(--brand-surface-muted);
  padding: 1px 5px;
  border-radius: 5px;
  font-size: 11.5px;
  color: var(--brand-text);
}
.note {
  margin: 12px 0 0;
  font-size: 12px;
  line-height: 1.7;
  color: var(--brand-text-tertiary);
}

.prio,
.flow {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.prio li {
  font-size: 12.5px;
  color: var(--brand-text-secondary);
}
.prio li span {
  margin-left: 8px;
  color: var(--brand-text-tertiary);
}
.flow {
  list-style: none;
  padding-left: 0;
}
.flow li {
  display: flex;
  gap: 10px;
  font-size: 12.5px;
  color: var(--brand-text-secondary);
  line-height: 1.6;
}
.flow-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--brand-lime);
  margin-top: 6px;
  flex: none;
  box-shadow: 0 0 0 3px rgba(201, 255, 61, 0.25);
}

/* fields table */
.table-wrap {
  overflow-x: auto;
}
.fields {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}
.fields th {
  text-align: left;
  padding: 8px 10px;
  font-weight: 600;
  color: var(--brand-text-tertiary);
  border-bottom: 1px solid var(--brand-border);
  white-space: nowrap;
}
.fields td {
  padding: 10px;
  border-bottom: 1px solid var(--brand-border-soft);
  color: var(--brand-text-secondary);
  vertical-align: top;
}
.fields tr:last-child td {
  border-bottom: none;
}
.fields .tag {
  font-size: 10.5px;
  line-height: 16px;
  padding: 0 6px;
}
.mono-sm {
  font-family: var(--mono, ui-monospace, Consolas, monospace);
  font-size: 11.5px;
  color: var(--brand-text-tertiary);
  word-break: break-all;
}

/* limits */
.limits {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.limit {
  padding: 12px;
  border-radius: 12px;
  background: var(--brand-surface-muted);
  text-align: center;
}
.limit-num {
  display: block;
  font-size: 18px;
  font-weight: 800;
  color: var(--brand-text);
  font-variant-numeric: tabular-nums;
}
.limit-label {
  font-size: 11px;
  color: var(--brand-text-tertiary);
}

/* faq */
.faq-a {
  font-size: 12.5px;
  line-height: 1.8;
  color: var(--brand-text-secondary);
}

/* cta */
.cta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  padding: 20px 24px;
  border-radius: 18px;
  background: linear-gradient(120deg, #0b3fd6 0%, #146bff 60%, #2f8bff 100%);
  color: #fff;
  flex-wrap: wrap;
}
.cta-title {
  font-size: 18px;
  font-weight: 800;
}
.cta-desc {
  margin-top: 4px;
  font-size: 12.5px;
  opacity: 0.85;
}

@media (max-width: 1100px) {
  .hero,
  .grid-2 {
    grid-template-columns: 1fr;
  }
  .steps {
    grid-template-columns: 1fr;
  }
  .limits {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 768px) {
  .hero {
    padding: 20px 16px;
  }
  .hero-title {
    font-size: 21px;
  }
  .hero-code {
    display: none;
  }
  .grid-2,
  .steps {
    gap: 10px;
  }
  .panel {
    padding: 14px;
  }
  .cta {
    padding: 16px;
  }
}
</style>
