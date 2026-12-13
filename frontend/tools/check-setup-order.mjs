#!/usr/bin/env node
/**
 * 检查 <script setup> 里的「先用后定义」。
 *
 * 为什么需要它：Vue 的 setup 是同步执行的普通函数，模块顶层的 `const x = ref(f())`
 * 如果 `f` 在后面才声明，会直接抛 `Cannot access 'f' before initialization`（TDZ），
 * 而开发模式下表现就是**整页白屏**，控制台一行错，页面什么都不给你。
 * 这个坑本仓库已经踩过三次（Welcome / Presets / GlobalFilters），所以做成脚本。
 *
 * 用法（frontend 目录）：
 *     node tools/check-setup-order.mjs
 * 退出码：0 干净，1 有问题（打印文件:行 与引用名）
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const SRC = join(ROOT, 'src')

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    const st = statSync(p)
    if (st.isDirectory()) walk(p, out)
    else if (name.endsWith('.vue')) out.push(p)
  }
  return out
}

function setupBlock(text) {
  const m = text.match(/<script setup[^>]*>([\s\S]*?)<\/script>/)
  return m ? m[1] : null
}

// 去掉字符串、模板串、注释，避免把文案里的词当成标识符
function strip(code) {
  return code
    .replace(/\/\*[\s\S]*?\*\//g, ' ')
    .replace(/\/\/[^\n]*/g, ' ')
    .replace(/`(?:\\.|[^`\\])*`/g, '``')
    .replace(/'(?:\\.|[^'\\])*'/g, "''")
    .replace(/"(?:\\.|[^"\\])*"/g, '""')
}

const DECL = /^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=/
const FUNC = /^(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)/

const problems = []

for (const file of walk(SRC)) {
  const block = setupBlock(readFileSync(file, 'utf8'))
  if (!block) continue

  const lines = block.split('\n')
  const declaredAt = new Map()

  lines.forEach((raw, i) => {
    if (/^\s/.test(raw)) return // 只看模块顶层（列 0）的声明
    const code = strip(raw)
    const d = code.match(DECL) || code.match(FUNC)
    if (d && !declaredAt.has(d[1])) declaredAt.set(d[1], i + 1)
  })

  lines.forEach((raw, i) => {
    if (/^\s/.test(raw)) return
    const code = strip(raw)
    const d = code.match(DECL)
    if (!d) return
    const name = d[1]
    const rhs = code.slice(code.indexOf('=') + 1).trim()

    // 箭头函数 / function 表达式是惰性的，引用后面的声明没问题
    if (/^(async\s*)?(\(|function\b)/.test(rhs) && !/^\([^)]*\)\s*=>/.test(rhs)) {
      if (/^(async\s*)?function\b/.test(rhs)) return
    }
    if (/^(async\s*)?\([^)]*\)\s*=>/.test(rhs)) return

    for (const m of rhs.matchAll(/([A-Za-z_$][\w$]*)\s*(\(|\b)/g)) {
      const ref = m[1]
      if (ref === name) continue
      const declLine = declaredAt.get(ref)
      if (declLine && declLine > i + 1) {
        problems.push({
          file: relative(ROOT, file).replace(/\\/g, '/'),
          line: i + 1,
          ref,
          declLine,
          snippet: raw.trim().slice(0, 90),
        })
      }
    }
  })
}

if (!problems.length) {
  console.log('✓ <script setup> 顶层没有「先用后定义」')
  process.exit(0)
}

console.log(`✗ 发现 ${problems.length} 处「先用后定义」（会整页白屏）：`)
for (const p of problems) {
  console.log(`  ${p.file}:${p.line}  引用 ${p.ref}（在第 ${p.declLine} 行才声明）`)
  console.log(`      ${p.snippet}`)
}
process.exit(1)
