#!/usr/bin/env node
/**
 * 页面渲染冒烟：把每个页面真的 render 一次，抓「整页白屏」这类问题。
 *
 * 为什么需要：编译通过 ≠ 页面能出来。`<script setup>` 里「先用后定义」、
 * 模板里引用了不存在的变量、setup 里直接抛错，Vite 都会编译成功，
 * 但浏览器里是一片空白（本仓库的 Presets / GlobalFilters / Welcome 都踩过）。
 *
 * 做法：jsdom 造一个最小浏览器环境 → Vite SSR 加载组件 → renderToString。
 * setup 与模板渲染阶段的错误都会在这里炸出来。
 *
 * 用法（frontend 目录）：
 *     node tools/render-smoke.mjs            # 全部页面
 *     node tools/render-smoke.mjs ops        # 只跑路径含 ops 的页面
 *
 * 退出码：0 全绿，1 有页面渲染失败
 */
import { readdirSync, statSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

import { JSDOM } from 'jsdom'
import { createServer } from 'vite'
import { createSSRApp, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createPinia } from 'pinia'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const SRC = join(ROOT, 'src')
const filter = process.argv[2] || ''

// ---------------------------------------------------------------- 浏览器环境
const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'http://127.0.0.1:3000/',
  pretendToBeVisual: true,
})
const { window } = dom

// 把 jsdom window 上「浏览器才有」的东西整体摊到 globalThis：
// 只抄白名单会一直缺（ShadowRoot / Element / HTMLInputElement… 每次换页面缺一个新名字）
for (const key of Object.getOwnPropertyNames(window)) {
  if (key in globalThis && key !== 'window' && key !== 'document') continue
  try {
    const value = window[key]
    Object.defineProperty(globalThis, key, {
      value,
      configurable: true,
      writable: true,
      enumerable: false,
    })
  } catch {
    /* 有些属性是只读的，跳过即可 */
  }
}
globalThis.window = window
globalThis.document = window.document

for (const key of ['ResizeObserver', 'IntersectionObserver']) {
  globalThis[key] = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  window[key] = globalThis[key]
}

// jsdom 没有 EventSource / fetch 之外的拖累，但 echarts 会摸 canvas，这里给个空实现
window.HTMLCanvasElement.prototype.getContext = () => null

// ---------------------------------------------------------------- 组件清单

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) walk(p, out)
    else if (name.endsWith('.vue')) out.push(p)
  }
  return out
}

const files = walk(SRC)
  .filter((f) => {
    const rel = f.replace(/\\/g, '/')
    return !rel.includes('/src/components/') && !rel.includes('/src/layouts/')
  })
  .filter((f) => (filter ? f.replace(/\\/g, '/').includes(filter) : true))

// ---------------------------------------------------------------- 渲染

const vite = await createServer({
  root: ROOT,
  logLevel: 'error',
  server: { middlewareMode: true, watch: { ignored: ['**/tools/**'] } },
  appType: 'custom',
  ssr: { noExternal: ['ant-design-vue', '@ant-design/icons-vue'] },
})

const routerStub = {
  push: () => Promise.resolve(),
  replace: () => Promise.resolve(),
  back: () => {},
  currentRoute: { value: { path: '/', query: {}, params: {}, meta: {} } },
}

let failed = 0
const failures = []

for (const file of files) {
  const rel = relative(ROOT, file).replace(/\\/g, '/')
  const id = '/' + rel
  try {
    const mod = await vite.ssrLoadModule(id)
    const comp = mod.default || Object.values(mod).find((v) => v && typeof v === 'object')
    if (!comp) throw new Error('模块没有默认导出组件')

    const app = createSSRApp({ render: () => h(comp) })
    app.use(createPinia())
    app.provide('router', routerStub)
    app.config.warnHandler = () => {}
    app.config.errorHandler = (err) => {
      throw err
    }
    const html = await renderToString(app)
    if (typeof html !== 'string' || html.length === 0) throw new Error('渲染结果为空')
    console.log(`  [OK]   ${rel}`)
  } catch (err) {
    failed += 1
    const msg = String((err && err.message) || err).split('\n')[0]
    failures.push({ rel, msg })
    console.log(`  [FAIL] ${rel}\n         ${msg}`)
  }
}

await vite.close()

if (failures.length) {
  console.log('\n失败明细：')
  for (const f of failures) console.log(`  - ${f.rel}: ${f.msg}`)
}
console.log(`\n${failed ? '✗' : '✓'} 页面渲染冒烟：${files.length} 个文件，失败 ${failed}`)
process.exit(failed ? 1 : 0)
