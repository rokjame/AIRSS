<script setup lang="ts">
/**
 * 个人中心与管理员运维看板：
 * 包含账号信息、AI 状态与本月算力额度消耗、全库未读重算及源健康检测。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  UserOutlined,
  CrownOutlined,
  LogoutOutlined,
  RobotOutlined,
  PieChartOutlined,
  SyncOutlined,
} from '@ant-design/icons-vue'
import {
  Progress as AProgress,
  message,
} from 'ant-design-vue'

import PageHeader from '@/components/PageHeader.vue'
import { api, ApiError, type AiStatus, type UsageReport, type User } from '@/api'
import { useFeedStore } from '@/stores/feed'
import { useSessionStore } from '@/stores/session'

const session = useSessionStore()
const feeds = useFeedStore()
const router = useRouter()

const users = ref<User[]>([])
const registrationOpen = ref(false)
const aiStatus = ref<AiStatus>({ enabled: false, supports_embeddings: false, target_language: '' })
const usage = ref<UsageReport | null>(null)
const error = ref('')
const working = ref(false)

const monthSpent = computed(() => {
  if (!usage.value) return '—'
  return formatCost(usage.value.month_spent_micros)
})
const limit = computed(() => (usage.value ? formatCost(usage.value.limit_micros) : '—'))
const budgetUsed = computed(() => {
  if (!usage.value || usage.value.limit_micros <= 0) return 0
  return Math.min(100, Math.round((usage.value.month_spent_micros / usage.value.limit_micros) * 100))
})

function formatCost(micros: number): string {
  return `$${(micros / 1_000_000).toFixed(2)}`
}

onMounted(async () => {
  if (session.status == null) await session.refresh()
  await Promise.all([loadAi(), loadFeeds()])

  if (session.isAdmin) {
    await Promise.all([loadAdmin(), loadUsage()])
  }
})

async function loadAi(): Promise<void> {
  try {
    aiStatus.value = await api.aiStatus()
  } catch {
    aiStatus.value = { enabled: false, supports_embeddings: false, target_language: '' }
  }
}

async function loadFeeds(): Promise<void> {
  try {
    if (feeds.subscriptions.length === 0) await feeds.loadSubscriptions()
  } catch {
    // 忽略
  }
}

async function loadAdmin(): Promise<void> {
  try {
    users.value = await api.adminUsers()
    const settings = await api.adminSettings()
    registrationOpen.value = settings.registration_open
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '管理信息加载失败'
  }
}

async function loadUsage(): Promise<void> {
  try {
    usage.value = await api.usage()
  } catch {
    usage.value = null
  }
}

async function toggleRegistration(): Promise<void> {
  working.value = true
  try {
    await api.setRegistration(!registrationOpen.value)
    registrationOpen.value = !registrationOpen.value
    message.success(registrationOpen.value ? '已开放注册' : '已关闭注册')
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '设置失败'
    message.error(error.value)
  } finally {
    working.value = false
  }
}

async function recompute(): Promise<void> {
  working.value = true
  try {
    const res = await api.recomputeCounts()
    message.success(`重算完成：修正了 ${res.fixed} 处计数偏差`)
    await feeds.refreshAll()
  } catch (exc) {
    message.error(exc instanceof ApiError ? exc.message : '重算失败')
  } finally {
    working.value = false
  }
}

async function logout(): Promise<void> {
  await session.logout()
  await router.replace('/login')
}
</script>

<template>
  <div class="flex h-full flex-col bg-[var(--bg-surface)] text-[var(--text-primary)]">
    <!-- 全站统一标准化标题栏 -->
    <PageHeader
      title="账户与运行监控"
      subtitle="个人身份凭据、服务资源与管理运维状态"
      :icon="UserOutlined"
    >
      <template #actions>
        <button
          class="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] px-3 py-1.5 text-xs text-[var(--text-secondary)] hover:text-rose-500 hover:border-rose-500/30 transition-colors cursor-pointer"
          @click="logout"
        >
          <LogoutOutlined />
          <span>退出登录</span>
        </button>
      </template>
    </PageHeader>

    <main class="min-h-0 flex-1 overflow-y-auto px-4 sm:px-8 py-6 [scrollbar-gutter:stable] bg-[var(--bg-surface)]">
      <div class="mx-auto max-w-4xl space-y-6">
        <!-- 账号信息卡片 -->
        <section class="glass-card rounded-2xl p-6 flex items-center justify-between bg-[var(--bg-surface-raised)] shadow-xs border border-[var(--border-subtle)]">
          <div class="flex items-center gap-4">
            <div
              class="size-14 rounded-2xl bg-[var(--primary-color)] text-white flex items-center justify-center text-xl shadow-xs"
            >
              <CrownOutlined v-if="session.isAdmin" />
              <UserOutlined v-else />
            </div>
            <div>
              <div class="flex items-center gap-2">
                <span class="text-base font-bold text-[var(--text-primary)]">
                  {{ session.user?.display_name || '读者' }}
                </span>
                <span
                  v-if="session.isAdmin"
                  class="rounded-full px-2.5 py-0.5 text-[10px] font-bold bg-[var(--primary-color)]/10 text-[var(--primary-color)] border border-[var(--primary-color)]/20"
                >
                  系统管理员
                </span>
                <span
                  v-else
                  class="rounded-full px-2.5 py-0.5 text-[10px] font-medium bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border border-[var(--border-subtle)]"
                >
                  普通成员
                </span>
              </div>
              <p class="text-xs font-mono text-[var(--text-muted)] mt-1">
                {{ session.user?.email }}
              </p>
            </div>
          </div>
        </section>

        <!-- AI 状态卡片 -->
        <section class="glass-card rounded-2xl p-5 space-y-3">
          <div class="flex items-center justify-between">
            <div class="flex items-center gap-2">
              <RobotOutlined class="text-[var(--primary-color)] text-base" />
              <h3 class="text-xs font-semibold text-[var(--text-primary)]">AI 智能分析引擎状态</h3>
            </div>
            <span
              class="px-2.5 py-0.5 rounded-full text-[11px] font-semibold border"
              :class="
                aiStatus.enabled
                  ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] border-[var(--primary-color)]/20'
                  : 'bg-[var(--bg-surface-sunken)] text-[var(--text-muted)] border-[var(--border-subtle)]'
              "
            >
              {{ aiStatus.enabled ? '服务已就绪' : '未配置服务' }}
            </span>
          </div>

          <div class="grid grid-cols-2 md:grid-cols-3 gap-3 pt-1 text-xs">
            <div class="p-3 rounded-xl bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)]">
              <div class="text-[var(--text-muted)] text-[10px]">向量检索支持</div>
              <div class="font-semibold mt-1" :class="aiStatus.supports_embeddings ? 'text-[var(--primary-color)]' : 'text-[var(--text-muted)]'">
                {{ aiStatus.supports_embeddings ? '已启用 (Embeddings)' : '不可用' }}
              </div>
            </div>
            <div class="p-3 rounded-xl bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)]">
              <div class="text-[var(--text-muted)] text-[10px]">翻译语言目标</div>
              <div class="font-semibold text-[var(--text-primary)] mt-1">
                {{ aiStatus.target_language || '系统默认' }}
              </div>
            </div>
            <div class="p-3 rounded-xl bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)] col-span-2 md:col-span-1">
              <div class="text-[var(--text-muted)] text-[10px]">模型协同机制</div>
              <div class="font-semibold text-[var(--text-primary)] mt-1">
                SSE 流式实时推送
              </div>
            </div>
          </div>
        </section>

        <!-- 管理员：本月用量与算力开销 -->
        <section v-if="session.isAdmin" class="glass-card rounded-2xl p-5 space-y-4" data-testid="usage-panel">
          <div class="flex items-center justify-between">
            <div class="flex items-center gap-2">
              <PieChartOutlined class="text-[var(--primary-color)] text-base" />
              <h3 class="text-xs font-semibold text-[var(--text-primary)]">本月 AI 算力与额度消耗</h3>
            </div>
            <span class="text-xs font-mono font-medium text-[var(--text-primary)]">
              {{ monthSpent }} / {{ limit }}
            </span>
          </div>

          <!-- 额度进度条：上方已给出精确数字，这里不再重复显示百分比标签。
               overflow-hidden 裁掉 active 状态的流光伪元素，避免它撑出 8px 假溢出 -->
          <div class="min-w-0 overflow-hidden">
            <a-progress
              :percent="budgetUsed"
              :show-info="false"
              :status="budgetUsed >= 90 ? 'exception' : 'active'"
            />
          </div>

          <div v-if="usage && usage.features && usage.features.length > 0" class="pt-2">
            <table class="w-full text-xs">
              <thead class="text-[var(--text-muted)] border-b border-[var(--border-subtle)]">
                <tr>
                  <th class="text-left font-medium pb-2">功能特性</th>
                  <th class="text-right font-medium pb-2">调用次数</th>
                  <th class="text-right font-medium pb-2">支出成本</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-[var(--border-subtle)]">
                <tr v-for="item in usage.features" :key="item.feature">
                  <td class="py-2 font-medium text-[var(--text-secondary)]">{{ item.feature }}</td>
                  <td class="py-2 text-right font-mono text-[var(--text-muted)]">{{ item.calls }}</td>
                  <td class="py-2 text-right font-mono font-semibold text-[var(--text-primary)]">
                    {{ formatCost(item.cost_micros) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="text-xs text-[var(--text-muted)] py-2 text-center">
            本月暂无 AI 算力调用记录。
          </p>
        </section>

        <!-- 管理员：开放注册开关 -->
        <section v-if="session.isAdmin" class="glass-card rounded-2xl p-5 space-y-3">
          <div class="flex items-center justify-between">
            <div>
              <h3 class="text-xs font-semibold text-[var(--text-primary)]">开放用户自注册通道</h3>
              <p class="text-[11px] text-[var(--text-muted)] mt-0.5">
                关闭后仅管理员可在控制台新增账户。当前全库共有 {{ users.length }} 位注册用户。
              </p>
            </div>
            <button
              class="px-3 py-1.5 rounded-xl text-xs font-semibold spring-transition shadow-xs"
              :class="
                registrationOpen
                  ? 'bg-[var(--primary-color)] text-white shadow-xs'
                  : 'bg-[var(--bg-surface-raised)] text-[var(--text-secondary)] border border-[var(--border-subtle)]'
              "
              :disabled="working"
              data-testid="toggle-registration"
              @click="toggleRegistration"
            >
              {{ registrationOpen ? '已开放公开注册' : '已关闭注册' }}
            </button>
          </div>
        </section>

        <!-- 数据与计数一致性维护 -->
        <section class="glass-card rounded-2xl p-5 space-y-3">
          <div class="flex items-center justify-between">
            <div>
              <h3 class="text-xs font-semibold text-[var(--text-primary)]">未读计数一致性全库校验</h3>
              <p class="text-[11px] text-[var(--text-muted)] mt-0.5">
                扫描校验数据库未读状态计数器，不会改动或清除任何文章与标记。
              </p>
            </div>
            <button
              class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)] text-xs text-[var(--text-primary)] hover:border-[var(--primary-color)] spring-transition disabled:opacity-40"
              :disabled="working"
              @click="recompute"
            >
              <SyncOutlined :spin="working" />
              <span>校准未读计数</span>
            </button>
          </div>
        </section>
      </div>
    </main>
  </div>
</template>
