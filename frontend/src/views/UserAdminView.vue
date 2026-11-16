<script setup lang="ts">
/**
 * 用户与系统管理中心 (仅管理员可访问)。
 * 提供用户列表审计、注册开放开关控制、新用户开户引导与权限状态看板。
 */
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import {
  Table as ATable,
  Button as AButton,
  Avatar as AAvatar,
  Input as AInput,
  InputPassword as AInputPassword,
  Switch as ASwitch,
  Modal as AModal,
  Result as AResult,
  message,
} from 'ant-design-vue'
import {
  UserOutlined,
  CrownOutlined,
  UserAddOutlined,
  ReloadOutlined,
  SearchOutlined,
  LockOutlined,
  UnlockOutlined,
  TeamOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons-vue'

import PageHeader from '@/components/PageHeader.vue'
import { api, ApiError, type User, type AdminSettings } from '@/api'
import { useSessionStore } from '@/stores/session'

const session = useSessionStore()
const router = useRouter()

const loading = ref(false)
const users = ref<User[]>([])
const settings = ref<AdminSettings | null>(null)
const searchQuery = ref('')
const updatingReg = ref(false)

// 新增用户模态框
const modalVisible = ref(false)
const submitting = ref(false)
const newUserForm = ref({
  email: '',
  password: '',
  display_name: '',
})

const isAdmin = computed(() => session.user?.role === 'admin')

const filteredUsers = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  if (!q) return users.value
  return users.value.filter(
    (u) =>
      u.email.toLowerCase().includes(q) ||
      (u.display_name && u.display_name.toLowerCase().includes(q)) ||
      u.role.toLowerCase().includes(q),
  )
})

const columns = [
  {
    title: '用户身份',
    dataIndex: 'user',
    key: 'user',
  },
  {
    title: '角色权限',
    dataIndex: 'role',
    key: 'role',
    width: 140,
  },
  {
    title: '用户 ID',
    dataIndex: 'id',
    key: 'id',
    width: 100,
  },
]

async function loadData() {
  if (!isAdmin.value) return
  loading.value = true
  try {
    const [userList, adminSet] = await Promise.all([
      api.adminUsers(),
      api.adminSettings(),
    ])
    users.value = userList
    settings.value = adminSet
  } catch (err) {
    const msg = err instanceof ApiError ? err.message : '加载管理数据失败'
    message.error(msg)
  } finally {
    loading.value = false
  }
}

async function handleToggleRegistration(checked: boolean | string | number) {
  updatingReg.value = true
  const open = Boolean(checked)
  try {
    await api.setRegistration(open)
    if (settings.value) {
      settings.value.registration_open = open
    }
    message.success(open ? '已开启开放注册' : '已关闭开放注册')
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '更新注册开关失败')
  } finally {
    updatingReg.value = false
  }
}

async function handleCreateUser() {
  if (!newUserForm.value.email || !newUserForm.value.password) {
    message.warning('请填写完整的邮箱与密码')
    return
  }
  submitting.value = true
  try {
    await api.register(
      newUserForm.value.email,
      newUserForm.value.password,
      newUserForm.value.display_name,
    )
    message.success('新用户创建成功')
    modalVisible.value = false
    newUserForm.value = { email: '', password: '', display_name: '' }
    await loadData()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '创建用户失败')
  } finally {
    submitting.value = false
  }
}

onMounted(() => {
  if (isAdmin.value) {
    loadData()
  }
})
</script>

<template>
  <div class="flex h-full flex-col bg-[var(--bg-surface)] text-[var(--text-primary)]">
    <!-- 无权限提示 -->
    <div v-if="!isAdmin" class="flex-1 flex items-center justify-center p-8">
      <a-result
        status="403"
        title="403 访问受限"
        sub-title="抱歉，只有系统管理员角色（admin）有权限访问用户管理中心。"
      >
        <template #extra>
          <a-button type="primary" @click="router.push({ name: 'unread' })">
            返回阅读主页
          </a-button>
        </template>
      </a-result>
    </div>

    <!-- 管理员控制台 -->
    <template v-else>
      <!-- 全站统一标准化标题栏 -->
      <PageHeader
        title="用户与权限管理"
        subtitle="集中管理注册凭据、系统接入策略与用户目录"
        :icon="SafetyCertificateOutlined"
        :badge="users.length"
      >
        <template #actions>
          <a-button :loading="loading" size="small" @click="loadData">
            <template #icon><ReloadOutlined /></template>
            刷新
          </a-button>
          <a-button type="primary" size="small" @click="modalVisible = true">
            <template #icon><UserAddOutlined /></template>
            新增用户
          </a-button>
        </template>
      </PageHeader>

      <!-- 主体独立滚动面板：采用全站统一的 max-w-4xl 标准黄金布局 -->
      <main class="flex-1 min-w-0 h-full overflow-y-auto px-4 sm:px-8 py-6 [scrollbar-gutter:stable] bg-[var(--bg-surface)]">
        <div class="mx-auto max-w-4xl space-y-6">
          <!-- 核心指标与开关卡片 -->
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <!-- 用户总数卡片 -->
            <div class="glass-card rounded-2xl p-5 flex items-center justify-between border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] shadow-xs">
              <div class="flex items-center gap-4">
                <div class="w-12 h-12 rounded-2xl bg-[var(--primary-color)]/10 text-[var(--primary-color)] flex items-center justify-center text-xl">
                  <TeamOutlined />
                </div>
                <div>
                  <div class="text-xs text-[var(--text-muted)] font-medium">注册用户总数</div>
                  <div class="text-2xl font-bold font-mono tracking-tight text-[var(--text-primary)] mt-0.5">
                    {{ settings?.user_count ?? users.length }}
                    <span class="text-xs font-normal text-[var(--text-muted)] ml-1">名</span>
                  </div>
                </div>
              </div>
              <span class="text-xs px-2.5 py-1 rounded-full bg-[var(--primary-color)]/10 text-[var(--primary-color)] font-semibold">全域活跃</span>
            </div>

            <!-- 开放注册策略卡片 -->
            <div class="glass-card rounded-2xl p-5 flex items-center justify-between border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] shadow-xs">
              <div class="flex items-center gap-4">
                <div
                  class="w-12 h-12 rounded-2xl flex items-center justify-center text-xl transition-colors"
                  :class="settings?.registration_open ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)]' : 'bg-[var(--bg-surface-sunken)] text-[var(--text-muted)] border border-[var(--border-subtle)]'"
                >
                  <UnlockOutlined v-if="settings?.registration_open" />
                  <LockOutlined v-else />
                </div>
                <div>
                  <div class="text-xs text-[var(--text-muted)] font-medium">开放用户注册通道</div>
                  <div class="text-xs font-semibold text-[var(--text-primary)] mt-0.5">
                    {{ settings?.registration_open ? '当前允许公开注册' : '注册已锁定 (仅管理员可添加)' }}
                  </div>
                </div>
              </div>
              <a-switch
                :checked="settings?.registration_open ?? false"
                :loading="updatingReg"
                @change="handleToggleRegistration"
              />
            </div>
          </div>

          <!-- 用户列表表格区 -->
          <div class="glass-card rounded-2xl p-6 space-y-4 border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] shadow-xs">
            <div class="flex items-center justify-between gap-4 border-b border-[var(--border-subtle)] pb-3">
              <div class="text-sm font-semibold text-[var(--text-primary)]">用户档案清单</div>
              <div class="w-64">
                <a-input
                  v-model:value="searchQuery"
                  placeholder="搜索邮箱或昵称..."
                  allow-clear
                  size="small"
                >
                  <template #prefix><SearchOutlined class="text-[var(--text-muted)]" /></template>
                </a-input>
              </div>
            </div>

            <a-table
            :data-source="filteredUsers"
            :columns="columns"
            :loading="loading"
            :pagination="{ pageSize: 10, showTotal: (total: number) => `共 ${total} 位用户` }"
            row-key="id"
            size="middle"
            class="user-table-custom"
          >
            <!-- 用户身份列 -->
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'user'">
                <div class="flex items-center gap-3">
                  <a-avatar
                    :style="{
                      backgroundColor: record.role === 'admin' ? 'var(--primary-color)' : 'rgba(100, 116, 139, 0.4)',
                    }"
                  >
                    <template #icon>
                      <CrownOutlined v-if="record.role === 'admin'" />
                      <UserOutlined v-else />
                    </template>
                  </a-avatar>
                  <div>
                    <div class="font-medium text-xs text-[var(--text-primary)]">
                      {{ record.display_name || '未设置昵称' }}
                    </div>
                    <div class="text-[11px] font-mono text-[var(--text-muted)]">
                      {{ record.email }}
                    </div>
                  </div>
                </div>
              </template>

              <!-- 角色列 -->
              <template v-else-if="column.key === 'role'">
                <span
                  class="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-semibold border leading-tight"
                  :class="
                    record.role === 'admin'
                      ? 'bg-[var(--primary-color)]/10 text-[var(--primary-color)] border-[var(--primary-color)]/20'
                      : 'bg-[var(--bg-surface-sunken)] text-[var(--text-secondary)] border-[var(--border-subtle)]'
                  "
                >
                  <CrownOutlined v-if="record.role === 'admin'" class="mr-1 text-[10px]" />
                  {{ record.role === 'admin' ? '管理员 (Admin)' : '普通用户' }}
                </span>
              </template>

              <!-- ID 列 -->
              <template v-else-if="column.key === 'id'">
                <span class="font-mono text-xs text-[var(--text-muted)]">#{{ record.id }}</span>
              </template>
            </template>
          </a-table>
        </div>
      </div>
    </main>

      <!-- 新增用户模态框 -->
      <a-modal
        v-model:open="modalVisible"
        title="新增系统用户"
        :confirm-loading="submitting"
        ok-text="确认创建"
        cancel-text="取消"
        @ok="handleCreateUser"
      >
        <div class="py-2 space-y-4 text-xs">
          <div>
            <label class="block text-[var(--text-secondary)] font-medium mb-1">电子邮箱 *</label>
            <a-input v-model:value="newUserForm.email" placeholder="user@example.com" />
          </div>
          <div>
            <label class="block text-[var(--text-secondary)] font-medium mb-1">登录密码 *</label>
            <a-input-password v-model:value="newUserForm.password" placeholder="设置初始密码" />
          </div>
          <div>
            <label class="block text-[var(--text-secondary)] font-medium mb-1">显示昵称 (可选)</label>
            <a-input v-model:value="newUserForm.display_name" placeholder="例如：Alex" />
          </div>
        </div>
      </a-modal>
    </template>
  </div>
</template>

<style scoped>
:deep(.user-table-custom .ant-table) {
  background: transparent !important;
}
:deep(.user-table-custom .ant-table-thead > tr > th) {
  background: var(--bg-surface-raised) !important;
  color: var(--text-secondary) !important;
  font-size: 11px;
  font-weight: 600;
  border-bottom: 1px solid var(--border-subtle);
}
:deep(.user-table-custom .ant-table-tbody > tr > td) {
  border-bottom: 1px solid var(--border-subtle);
  font-size: 12px;
}
</style>
