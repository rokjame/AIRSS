/**
 * PWA 注册与在线状态。
 *
 * 只在生产构建里注册 Service Worker：开发期 Vite 提供的是未压缩模块，
 * 一旦被 SW 缓存，改代码不生效，会浪费大量时间排查"为什么没更新"。
 */

import { ref } from 'vue'

export const online = ref(typeof navigator === 'undefined' ? true : navigator.onLine)

export function watchConnectivity(): void {
  if (typeof window === 'undefined') return
  window.addEventListener('online', () => {
    online.value = true
  })
  window.addEventListener('offline', () => {
    online.value = false
  })
}

export function registerServiceWorker(): void {
  if (!import.meta.env.PROD || typeof navigator === 'undefined' || !('serviceWorker' in navigator)) {
    return
  }
  window.addEventListener('load', () => {
    // 注册失败不影响阅读：没有 SW 只是离线时读不到缓存
    void navigator.serviceWorker.register('/sw.js').catch(() => undefined)
  })
}
