/**
 * 极验 v4（行为验证）前端封装。
 *
 * 用法：
 *   const gee = useGeeTest(() => security.value.captcha_id)
 *   const captcha = await gee.verify()   // 未启用返回 null；用户取消则 reject
 *
 * 约定：
 * - 脚本走静态域名动态加载，本地/断网时不会把整页拖住（8 秒超时后放弃）；
 * - 同一个页面复用同一个实例（极验要求按 captchaId 复用，反复 init 会报错）；
 * - 用户关掉弹窗 → reject，调用方不要继续提交。
 */
import { ref } from 'vue'

const SCRIPT_SRC = 'https://static.geetest.com/v4/gt4.js'
let scriptPromise = null

function loadScript() {
  if (typeof window === 'undefined') return Promise.resolve(false)
  if (window.initGeetest4) return Promise.resolve(true)
  if (scriptPromise) return scriptPromise

  scriptPromise = new Promise((resolve) => {
    const script = document.createElement('script')
    script.src = SCRIPT_SRC
    script.async = true
    script.onload = () => resolve(!!window.initGeetest4)
    script.onerror = () => resolve(false)
    document.head.appendChild(script)
    // 国内网络偶尔会一直挂着，别让登录页等死
    window.setTimeout(() => resolve(!!window.initGeetest4), 8000)
  })
  return scriptPromise
}

export function useGeeTest(captchaIdGetter) {
  const ready = ref(false)
  //: 脚本/组件加载失败（常见原因：公网域名没加进极验白名单）
  const failed = ref(false)
  let instance = null
  let pending = null

  const currentId = () =>
    typeof captchaIdGetter === 'function' ? captchaIdGetter() : captchaIdGetter

  const init = async () => {
    const captchaId = currentId()
    if (!captchaId) return false
    if (instance) return true

    const loaded = await loadScript()
    if (!loaded || typeof window.initGeetest4 !== 'function') {
      failed.value = true
      return false
    }

    return new Promise((resolve) => {
      let settled = false
      const done = (value) => {
        if (!settled) {
          settled = true
          resolve(value)
        }
      }

      window.initGeetest4({ captchaId, product: 'bind', protocol: 'https://' }, (captcha) => {
        instance = captcha
        captcha.onReady(() => {
          ready.value = true
          done(true)
        })
        captcha.onSuccess(() => {
          const data = instance?.getValidate?.() || {}
          if (pending) {
            pending.resolve(data)
            pending = null
          }
        })
        captcha.onError(() => {
          failed.value = true
          if (pending) {
            pending.reject(new Error('验证码组件出错，请刷新重试'))
            pending = null
          }
        })
        captcha.onClose(() => {
          if (pending) {
            pending.reject(new Error('已取消验证'))
            pending = null
          }
        })
        window.setTimeout(() => done(!!instance), 6000)
      })
    })
  }

  /** 弹出验证：未启用返回 null；通过返回 {lot_number, captcha_output, pass_token, gen_time} */
  const verify = async () => {
    if (!currentId()) return null
    if (!instance) {
      const ok = await init()
      if (!ok) throw new Error('验证码加载失败，请检查网络后重试')
    }
    return new Promise((resolve, reject) => {
      pending = { resolve, reject }
      instance.showCaptcha()
    })
  }

  return { ready, failed, init, verify }
}
