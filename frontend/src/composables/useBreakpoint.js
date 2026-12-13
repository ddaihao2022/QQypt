import { onBeforeUnmount, onMounted, ref } from 'vue'

/**
 * 断点判断：整个前端只用这一个来源，别在每页各写一套 `window.innerWidth`。
 *
 * - mobile：<= 768px（手机竖屏；侧栏改抽屉、表格改卡片）
 * - tablet：<= 1024px（隐藏部分次要列）
 *
 * 用 matchMedia 而不是 resize 监听：只在跨过断点时触发一次，滚动时不做无谓计算。
 */
const MOBILE_QUERY = '(max-width: 768px)'
const TABLET_QUERY = '(max-width: 1024px)'

const isMobile = ref(false)
const isTablet = ref(false)

let mobileMql = null
let tabletMql = null
let refCount = 0

function sync() {
  isMobile.value = mobileMql ? mobileMql.matches : false
  isTablet.value = tabletMql ? tabletMql.matches : false
}

export function useBreakpoint() {
  onMounted(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return
    if (!mobileMql) {
      mobileMql = window.matchMedia(MOBILE_QUERY)
      tabletMql = window.matchMedia(TABLET_QUERY)
      mobileMql.addEventListener?.('change', sync)
      tabletMql.addEventListener?.('change', sync)
      sync()
    }
    refCount += 1
  })

  onBeforeUnmount(() => {
    refCount = Math.max(0, refCount - 1)
    // 还有别的组件在用就别拆监听
    if (refCount === 0 && mobileMql) {
      mobileMql.removeEventListener?.('change', sync)
      tabletMql?.removeEventListener?.('change', sync)
      mobileMql = null
      tabletMql = null
    }
  })

  return { isMobile, isTablet }
}
