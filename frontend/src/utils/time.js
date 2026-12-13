/**
 * 服务端时间统一解析。
 *
 * 后端一律用 `datetime.utcnow()` 存 UTC，序列化出来是 `"2026-12-13T13:31:12"`
 * ——**没有时区标记**。浏览器的 `new Date("2026-12-13T13:31:12")` 会按本地时区
 * 解析，于是北京时间显示成 13:31，而真实是 21:31，整整差 8 小时。
 *
 * 这里统一补一个 `Z` 再解析，`Date` 会自动转成本地时区。
 * 已经带时区的字符串（`...Z` / `...+08:00`）原样透传，不重复处理。
 */

const TZ_SUFFIX = /([zZ]|[+-]\d{2}:?\d{2})$/

export function parseServerTime(value) {
  if (!value) return null
  if (value instanceof Date) return value
  if (typeof value === 'number') return new Date(value)

  const raw = String(value).trim()
  if (!raw) return null
  if (TZ_SUFFIX.test(raw)) return new Date(raw)

  // "2026-12-13 13:31:12" 或 "2026-12-13T13:31:12" → 补 T 与 Z
  const normalized = raw.includes('T') ? raw : raw.replace(' ', 'T')
  return new Date(`${normalized}Z`)
}

/** "2026-12-13 21:31"，可选秒 */
export function formatDateTime(value, { seconds = false } = {}) {
  const d = parseServerTime(value)
  if (!d || Number.isNaN(d.getTime())) return ''
  const pad = (n) => String(n).padStart(2, '0')
  const base = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
  return seconds ? `${base}:${pad(d.getSeconds())}` : base
}

/** "2026/12/13 21:31:12"，跟随系统区域设置 */
export function formatServerTime(value) {
  const d = parseServerTime(value)
  if (!d || Number.isNaN(d.getTime())) return '-'
  return d.toLocaleString('zh-CN')
}

/** "2026-12-13" */
export function formatDate(value) {
  const d = parseServerTime(value)
  if (!d || Number.isNaN(d.getTime())) return ''
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

export default { parseServerTime, formatDateTime, formatServerTime, formatDate }
