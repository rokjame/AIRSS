/**
 * 登录状态。
 *
 * `status` 只在启动时请求一次，之后靠接口返回的 401 兜底：会话可能在任何
 * 时刻过期，与其每 5 秒轮询一次登录态，不如让 `api` 层的错误驱动登出。
 */

import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { api, ApiError, type AuthStatus, type User } from '@/api'
import { clear as clearContentCache } from '@/utils/contentCache'

export const useSessionStore = defineStore('session', () => {
  const status = ref<AuthStatus | null>(null)
  const loading = ref(false)
  const error = ref('')

  const user = computed<User | null>(() => status.value?.user ?? null)
  const authenticated = computed(() => Boolean(status.value?.authenticated))
  const needsSetup = computed(() => Boolean(status.value?.needs_setup))
  const registrationOpen = computed(() => Boolean(status.value?.registration_open))
  const isAdmin = computed(() => user.value?.role === 'admin')

  async function refresh(): Promise<void> {
    loading.value = true
    error.value = ''
    try {
      status.value = await api.authStatus()
    } catch (exc) {
      error.value = exc instanceof ApiError ? exc.message : '无法连接服务'
    } finally {
      loading.value = false
    }
  }

  async function login(email: string, password: string): Promise<void> {
    const result = await api.login(email, password)
    status.value = {
      authenticated: true,
      user: result,
      registration_open: registrationOpen.value,
      needs_setup: false,
    }
  }

  async function register(email: string, password: string, displayName: string): Promise<void> {
    const result = await api.register(email, password, displayName)
    status.value = {
      authenticated: true,
      user: result,
      registration_open: registrationOpen.value,
      needs_setup: false,
    }
  }

  async function logout(): Promise<void> {
    try {
      await api.logout()
    } finally {
      // 正文缓存不清会给下一个登录的人看到上一个账号读过什么
      clearContentCache()
      status.value = { authenticated: false, user: null, registration_open: true, needs_setup: false }
    }
  }

  /** 由轮询/请求的 401 调用，避免过期会话反复弹出错误 */
  function invalidate(): void {
    clearContentCache()
    status.value = { authenticated: false, user: null, registration_open: true, needs_setup: false }
  }

  return {
    status,
    loading,
    error,
    user,
    authenticated,
    needsSetup,
    registrationOpen,
    isAdmin,
    refresh,
    login,
    register,
    logout,
    invalidate,
  }
})
