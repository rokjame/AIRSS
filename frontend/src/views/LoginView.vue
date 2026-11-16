<script setup lang="ts">
/**
 * 现代极简登录 / 注册 / 管理员开户页。
 * 结合玻璃拟态与非线性动态缓动，打造优雅安全的身份验证体验。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  LockOutlined,
  MailOutlined,
  UserOutlined,
  CrownOutlined,
  ArrowRightOutlined,
  LoadingOutlined,
} from '@ant-design/icons-vue'

import { ApiError } from '@/api'
import { useSessionStore } from '@/stores/session'

const session = useSessionStore()
const router = useRouter()
const route = useRoute()

const email = ref('')
const password = ref('')
const displayName = ref('')
const submitting = ref(false)
const error = ref('')

/** 当开放注册时，用户可在登录与注册间自由切换，默认优先为登录 */
const authType = ref<'login' | 'register'>('login')

const mode = computed<'setup' | 'login' | 'register'>(() => {
  if (session.needsSetup) return 'setup'
  if (!session.registrationOpen) return 'login'
  return authType.value
})

const heading = computed(() => {
  if (mode.value === 'setup') return '创建管理员'
  return mode.value === 'register' ? '注册并开启阅读' : '登录你的账户'
})

const hint = computed(() => {
  if (mode.value === 'setup') return '当前系统尚未初始化用户，首个创建的账户将获得系统管理员 (admin) 权限。'
  return mode.value === 'register' ? '创建个人专属订阅库，阅读记录与语义知识库全端同步。' : '欢迎回来，请输入凭据继续你的沉浸阅读。'
})

const canSubmit = computed(
  () => email.value.trim().length > 0 && password.value.length >= 8 && !submitting.value,
)

onMounted(() => {
  if (session.status == null) void session.refresh()
})

function switchTo(type: 'login' | 'register') {
  authType.value = type
  error.value = ''
}

async function submit(): Promise<void> {
  if (!canSubmit.value) return
  submitting.value = true
  error.value = ''
  try {
    if (mode.value === 'login') {
      await session.login(email.value.trim(), password.value)
    } else {
      await session.register(email.value.trim(), password.value, displayName.value.trim())
    }
    const next = typeof route.query.next === 'string' ? route.query.next : '/home'
    await router.replace(next)
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '认证请求失败，请稍后重试'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="relative min-h-full flex items-center justify-center p-6 bg-[var(--bg-surface)] overflow-hidden">
    <!-- 背景流光氛围光斑 -->
    <div class="pointer-events-none absolute -top-40 -left-40 size-96 rounded-full bg-[var(--primary-color)]/10 blur-3xl" />
    <div class="pointer-events-none absolute -bottom-40 -right-40 size-96 rounded-full bg-[var(--primary-color)]/5 blur-3xl" />

    <div class="relative w-full max-w-md p-8 md:p-10 rounded-3xl bg-[var(--bg-surface-raised)] backdrop-blur-xl border border-[var(--border-subtle)] shadow-xl space-y-7 z-10">
      <!-- 品牌头部与排版 -->
      <div class="text-center space-y-3">
        <div class="size-12 rounded-2xl bg-[var(--primary-color)] text-white flex items-center justify-center mx-auto shadow-xs">
          <CrownOutlined v-if="mode === 'setup'" class="text-xl" />
          <span v-else class="text-xl font-bold select-none">✦</span>
        </div>
        <div>
          <h1 class="text-2xl md:text-3xl font-extrabold tracking-tight text-[var(--text-primary)]" style="font-family: var(--font-display)">
            AIRSS Reader
          </h1>
          <p class="text-sm font-semibold text-[var(--text-secondary)] mt-1.5">{{ heading }}</p>
          <p class="text-xs text-[var(--text-muted)] mt-1 max-w-xs mx-auto leading-relaxed">{{ hint }}</p>
        </div>
      </div>

      <!-- 登录 / 注册 分段切换栏 (仅在已初始化且开放注册时展示) -->
      <div
        v-if="!session.needsSetup && session.registrationOpen"
        class="flex p-0.5 rounded-xl bg-[var(--bg-surface-sunken)] border border-[var(--border-subtle)]"
      >
        <button
          type="button"
          class="flex-1 py-1.5 text-xs font-semibold rounded-lg spring-transition cursor-pointer"
          :class="
            authType === 'login'
              ? 'bg-[var(--bg-surface-raised)] text-[var(--primary-color)] shadow-xs font-bold'
              : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
          "
          @click="switchTo('login')"
        >
          账号登录
        </button>
        <button
          type="button"
          class="flex-1 py-1.5 text-xs font-semibold rounded-lg spring-transition cursor-pointer"
          :class="
            authType === 'register'
              ? 'bg-[var(--bg-surface-raised)] text-[var(--primary-color)] shadow-xs font-bold'
              : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
          "
          @click="switchTo('register')"
        >
          新用户注册
        </button>
      </div>

      <!-- 表单主体 -->
      <form class="space-y-4" data-testid="login-form" @submit.prevent="submit">
        <!-- 邮箱 -->
        <div class="space-y-1.5 text-left">
          <label class="text-xs font-bold text-[var(--text-secondary)]">电子邮箱</label>
          <div class="relative flex items-center">
            <span class="absolute left-3.5 text-[var(--text-muted)] text-sm pointer-events-none">
              <MailOutlined />
            </span>
            <input
              v-model="email"
              type="email"
              autocomplete="username"
              placeholder="name@example.com"
              class="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] pl-10 pr-3.5 py-2.5 text-sm text-[var(--text-primary)] outline-none focus:border-[var(--primary-color)] focus:bg-[var(--bg-surface-raised)] focus:ring-2 focus:ring-[var(--primary-color)]/20 spring-transition"
              data-testid="login-email"
            />
          </div>
        </div>

        <!-- 密码 -->
        <div class="space-y-1.5 text-left">
          <div class="flex justify-between items-center text-xs">
            <label class="font-bold text-[var(--text-secondary)]">密码</label>
            <span class="text-[10px] text-[var(--text-muted)] font-mono">至少 8 位字符</span>
          </div>
          <div class="relative flex items-center">
            <span class="absolute left-3.5 text-[var(--text-muted)] text-sm pointer-events-none">
              <LockOutlined />
            </span>
            <input
              v-model="password"
              type="password"
              :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
              placeholder="••••••••"
              class="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] pl-10 pr-3.5 py-2.5 text-sm text-[var(--text-primary)] outline-none focus:border-[var(--primary-color)] focus:bg-[var(--bg-surface-raised)] focus:ring-2 focus:ring-[var(--primary-color)]/20 spring-transition"
              data-testid="login-password"
            />
          </div>
        </div>

        <!-- 昵称 (注册或初始化时) -->
        <div v-if="mode !== 'login'" class="space-y-1.5 text-left">
          <label class="text-xs font-bold text-[var(--text-secondary)]">个性昵称 (可选)</label>
          <div class="relative flex items-center">
            <span class="absolute left-3.5 text-[var(--text-muted)] text-sm pointer-events-none">
              <UserOutlined />
            </span>
            <input
              v-model="displayName"
              type="text"
              autocomplete="off"
              placeholder="例如：Alex"
              class="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] pl-10 pr-3.5 py-2.5 text-sm text-[var(--text-primary)] outline-none focus:border-[var(--primary-color)] focus:bg-[var(--bg-surface-raised)] focus:ring-2 focus:ring-[var(--primary-color)]/20 spring-transition"
              data-testid="login-name"
            />
          </div>
        </div>

        <!-- 错误提示与快捷切换 -->
        <div v-if="error" class="text-xs text-rose-500 bg-rose-500/10 p-3 rounded-xl border border-rose-500/20 space-y-1.5" data-testid="login-error">
          <div>{{ error }}</div>
          <div v-if="error.includes('已被注册') || error.includes('already registered')" class="pt-1">
            <button
              type="button"
              class="inline-flex items-center gap-1 font-bold text-[var(--primary-color)] hover:underline cursor-pointer"
              @click="switchTo('login')"
            >
              <span>点此直接切换至「登录」模式</span>
              <ArrowRightOutlined class="text-[10px]" />
            </button>
          </div>
        </div>

        <!-- 提交按钮 -->
        <button
          type="submit"
          class="w-full rounded-xl bg-[var(--primary-color)] py-3 text-sm font-bold text-white hover:opacity-95 disabled:opacity-40 shadow-xs active:scale-[0.99] spring-transition flex items-center justify-center gap-2 cursor-pointer mt-2"
          :disabled="!canSubmit"
          data-testid="login-submit"
        >
          <LoadingOutlined v-if="submitting" />
          <template v-else>
            <span>{{ heading }}</span>
            <ArrowRightOutlined class="text-xs" />
          </template>
        </button>

        <!-- 底部快速切换文本 -->
        <div v-if="!session.needsSetup && session.registrationOpen" class="text-center pt-2">
          <button
            type="button"
            class="text-xs text-[var(--text-muted)] hover:text-[var(--primary-color)] transition-colors cursor-pointer"
            @click="switchTo(authType === 'login' ? 'register' : 'login')"
          >
            <span v-if="authType === 'login'">还没有账号？<span class="text-[var(--primary-color)] font-semibold">注册新账号</span></span>
            <span v-else>已有账号？<span class="text-[var(--primary-color)] font-semibold">立即登录</span></span>
          </button>
        </div>
      </form>
    </div>
  </div>
</template>
