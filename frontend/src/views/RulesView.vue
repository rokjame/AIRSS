<script setup lang="ts">
/**
 * 过滤规则：一条规则 = 一组条件 + 一组动作，抓取时对每篇新文章自动求值。
 *
 * 交互上刻意保持"一条规则一行卡片、展开编辑"的形态：规则天生是要比较的，
 * 用户需要同时看见几条才能判断顺序（只有第一条命中的规则生效）。用抽屉或
 * 弹窗编辑会遮住上下文，看不见自己的规则与别人的冲突。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import {
  FilterOutlined,
  PlusOutlined,
  DeleteOutlined,
  ArrowUpOutlined,
  ArrowDownOutlined,
  ThunderboltOutlined,
  PlayCircleOutlined,
  InfoCircleOutlined,
} from '@ant-design/icons-vue'
import {
  Select as ASelect,
  Input as AInput,
  Switch as ASwitch,
  Popconfirm as APopconfirm,
  Tooltip as ATooltip,
  Empty as AEmpty,
  message,
} from 'ant-design-vue'

import PageHeader from '@/components/PageHeader.vue'
import {
  api,
  ApiError,
  type Rule,
  type RuleCondition,
  type RuleList,
  type RulePayload,
} from '@/api'
import { useFeedStore } from '@/stores/feed'

const feeds = useFeedStore()

const loading = ref(false)
const saving = ref(false)
const meta = ref<RuleList | null>(null)
const rules = ref<Rule[]>([])
const expandedId = ref<number | null>(null)

/** 字段的中文标签与它适用的操作符集合。后端的 fields/actions 只给可选项，
 *  真正让界面可读的是这里的措辞。 */
const FIELD_LABELS: Record<string, string> = {
  feed_name: '订阅源名称',
  feed_category: '分类',
  article_title: '标题',
  article_content: '正文',
  article_summary: '摘要',
  author: '作者',
  url: '链接',
  article_tags: '标签',
  published_at: '发布时间',
  is_read: '已读状态',
  is_favorite: '收藏状态',
  is_hidden: '隐藏状态',
  is_read_later: '稍后读状态',
}
const BOOL_FIELDS = ['is_read', 'is_favorite', 'is_hidden', 'is_read_later']
const DATE_FIELDS = ['published_at']

const OPERATOR_LABELS: Record<string, string> = {
  contains: '包含',
  exact: '等于',
  regex: '正则匹配',
  before: '早于',
  after: '晚于',
}

const ACTION_LABELS: Record<string, string> = {
  favorite: '收藏',
  unfavorite: '取消收藏',
  hide: '隐藏',
  unhide: '取消隐藏',
  mark_read: '标为已读',
  mark_unread: '标为未读',
  read_later: '加入稍后读',
  remove_read_later: '移出稍后读',
}

const availableActions = computed(() => meta.value?.actions ?? [])

function fieldLabel(field: string): string {
  return FIELD_LABELS[field] ?? field
}

function actionLabel(action: string): string {
  return ACTION_LABELS[action] ?? action
}

function operatorLabel(operator: string): string {
  return OPERATOR_LABELS[operator] ?? operator
}

function isBoolField(field: string): boolean {
  return BOOL_FIELDS.includes(field)
}

function isDateField(field: string): boolean {
  return DATE_FIELDS.includes(field)
}

/** 新建规则的草稿。conditions 用 mutable 数组，直接绑到表单上。 */
interface Draft {
  name: string
  enabled: boolean
  conditions: RuleCondition[]
  actions: string[]
  applyToExisting: boolean
}

function blankDraft(): Draft {
  return {
    name: '',
    enabled: true,
    conditions: [newCondition()],
    actions: [],
    applyToExisting: false,
  }
}

function newCondition(): RuleCondition {
  return { field: 'article_title', operator: 'contains', logic: 'and', negate: false, values: [] }
}

const draft = reactive<Draft>(blankDraft())

/** 编辑中的已有规则。与 draft 分开，避免"新建"和"编辑"的状态互相污染。 */
const editing = ref<Rule | null>(null)
const editDraft = reactive<Draft>(blankDraft())

function toDraft(rule: Rule): Draft {
  return {
    name: rule.name,
    enabled: rule.enabled,
    conditions: rule.conditions.length ? rule.conditions.map((c) => ({ ...c, values: [...c.values] })) : [newCondition()],
    actions: [...rule.actions],
    applyToExisting: false,
  }
}

async function load(): Promise<void> {
  loading.value = true
  try {
    const result = await api.rules()
    meta.value = result
    rules.value = result.rules
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '加载规则失败')
  } finally {
    loading.value = false
  }
}

function addCondition(target: Draft): void {
  target.conditions.push(newCondition())
}

function removeCondition(target: Draft, index: number): void {
  target.conditions.splice(index, 1)
}

/** 切换字段时把操作符拽回该字段合法的取值，否则会留下"标题 + 早于"这种组合。 */
function onFieldChange(target: Draft, index: number, field: string): void {
  const condition = target.conditions[index]
  if (!condition) return
  condition.field = field
  if (isBoolField(field)) {
    condition.operator = 'exact'
    condition.values = ['true']
  } else if (isDateField(field)) {
    condition.operator = 'after'
    condition.values = []
  } else {
    condition.operator = 'contains'
    condition.values = []
  }
}

function conditionOperatorOptions(field: string): { value: string; label: string }[] {
  if (isBoolField(field)) return [{ value: 'exact', label: '等于' }]
  if (isDateField(field)) {
    return (meta.value?.date_operators ?? ['before', 'after']).map((op) => ({
      value: op,
      label: operatorLabel(op),
    }))
  }
  return (meta.value?.text_operators ?? ['contains', 'exact', 'regex']).map((op) => ({
    value: op,
    label: operatorLabel(op),
  }))
}

/** 多值输入用逗号分隔的自由文本。比一串动态输入框好用，尤其是粘一堆关键词。 */
function valuesText(condition: RuleCondition): string {
  return condition.values.join(', ')
}

function setValuesText(condition: RuleCondition, text: string): void {
  condition.values = text
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean)
}

function boolValue(condition: RuleCondition): string {
  return condition.values[0] === 'false' ? 'false' : 'true'
}

function setBoolValue(condition: RuleCondition, value: unknown): void {
  condition.values = [String(value)]
}

function validate(target: Draft): string | null {
  if (!target.name.trim()) return '请填写规则名称'
  if (target.actions.length === 0) return '至少选择一个动作'
  for (const [index, condition] of target.conditions.entries()) {
    if (!condition.values.length && !isBoolField(condition.field)) {
      return `第 ${index + 1} 个条件还没有填值`
    }
  }
  return null
}

function payloadOf(target: Draft): RulePayload {
  return {
    name: target.name.trim(),
    conditions: target.conditions,
    actions: target.actions,
    enabled: target.enabled,
    apply_to_existing: target.applyToExisting,
  }
}

async function createRule(): Promise<void> {
  const error = validate(draft)
  if (error) {
    message.warning(error)
    return
  }
  saving.value = true
  try {
    const result = await api.createRule(payloadOf(draft))
    message.success(
      result.applied > 0
        ? `规则已创建，并补应用到 ${result.applied} 篇文章`
        : '规则已创建',
    )
    Object.assign(draft, blankDraft())
    await load()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '创建规则失败')
  } finally {
    saving.value = false
  }
}

function startEdit(rule: Rule): void {
  expandedId.value = rule.id
  editing.value = rule
  Object.assign(editDraft, toDraft(rule))
}

function cancelEdit(): void {
  editing.value = null
  expandedId.value = null
}

async function saveEdit(): Promise<void> {
  if (!editing.value) return
  const error = validate(editDraft)
  if (error) {
    message.warning(error)
    return
  }
  saving.value = true
  try {
    await api.updateRule(editing.value.id, {
      name: editDraft.name.trim(),
      conditions: editDraft.conditions,
      actions: editDraft.actions,
      enabled: editDraft.enabled,
    })
    message.success('规则已保存')
    cancelEdit()
    await load()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '保存规则失败')
  } finally {
    saving.value = false
  }
}

async function toggleEnabled(rule: Rule, enabled: boolean): Promise<void> {
  try {
    await api.updateRule(rule.id, { enabled })
    rule.enabled = enabled
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '切换状态失败')
    await load()
  }
}

async function removeRule(rule: Rule): Promise<void> {
  try {
    await api.deleteRule(rule.id)
    message.success('规则已删除')
    if (expandedId.value === rule.id) cancelEdit()
    await load()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '删除规则失败')
  }
}

async function move(index: number, delta: number): Promise<void> {
  const target = index + delta
  if (target < 0 || target >= rules.value.length) return
  const ids = rules.value.map((item) => item.id)
  const moved = ids.splice(index, 1)[0]
  if (moved == null) return
  ids.splice(target, 0, moved)
  try {
    await api.reorderRules(ids)
    await load()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '调整顺序失败')
  }
}

async function applyToHistory(rule: Rule): Promise<void> {
  try {
    const result = await api.applyRule(rule.id)
    message.success(
      result.applied > 0 ? `已补应用到 ${result.applied} 篇文章` : '没有文章命中这条规则',
    )
    await feeds.loadCounts()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '补应用失败')
  }
}

async function applyAll(): Promise<void> {
  try {
    const result = await api.applyAllRules()
    message.success(
      result.applied > 0 ? `全部规则共影响 ${result.applied} 篇文章` : '没有文章命中任何规则',
    )
    await feeds.loadCounts()
  } catch (err) {
    message.error(err instanceof ApiError ? err.message : '补应用失败')
  }
}

function summaryOf(rule: Rule): string {
  if (!rule.conditions.length) return '匹配全部文章'
  return rule.conditions
    .map((condition, index) => {
      const prefix = index === 0 ? '' : condition.logic === 'or' ? '或 ' : '且 '
      const values = condition.values.join(' / ')
      const body = isBoolField(condition.field)
        ? `${fieldLabel(condition.field)} 为 ${boolValue(condition) === 'true' ? '是' : '否'}`
        : `${fieldLabel(condition.field)} ${operatorLabel(condition.operator)} ${values}`
      return `${prefix}${condition.negate ? '非(' + body + ')' : body}`
    })
    .join(' ')
}

onMounted(async () => {
  await load()
  if (feeds.subscriptions.length === 0) {
    await feeds.loadSubscriptions().catch(() => undefined)
  }
})
</script>

<template>
  <div class="flex h-full flex-col bg-[var(--bg-surface)] text-[var(--text-primary)]">
    <PageHeader
      title="过滤规则"
      subtitle="抓取时自动给文章打状态，只应用第一条命中的规则"
      :icon="FilterOutlined"
      :badge="rules.length"
    >
      <template #actions>
        <a-button size="small" :loading="loading" @click="load">刷新</a-button>
        <a-button size="small" @click="applyAll">
          <template #icon><PlayCircleOutlined /></template>
          补应用全部
        </a-button>
      </template>
    </PageHeader>

    <main
      class="flex-1 min-w-0 h-full overflow-y-auto px-4 sm:px-8 py-6 [scrollbar-gutter:stable]"
    >
      <div class="mx-auto max-w-3xl space-y-6">
        <!-- 机制说明：顺序优先级是这个功能最反直觉的一点，必须放在最上面 -->
        <div
          class="flex gap-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] px-4 py-3"
        >
          <InfoCircleOutlined class="mt-0.5 shrink-0 text-sm text-[var(--primary-color)]" />
          <p class="text-xs leading-relaxed text-[var(--text-secondary)]">
            新文章入库时按顺序逐条尝试，<strong class="text-[var(--text-primary)]">只应用第一条命中的规则</strong>，
            避免多条规则的动作互相覆盖。想调整优先级，用卡片右侧的上下箭头移动位置。
            规则属于你个人，不影响同一订阅源的其他读者。
          </p>
        </div>

        <!-- 新建 -->
        <section
          class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-5 shadow-xs"
        >
          <div class="mb-4 flex items-center gap-2">
            <PlusOutlined class="text-sm text-[var(--primary-color)]" />
            <h2 class="text-sm font-semibold">新建规则</h2>
          </div>

          <div class="space-y-4">
            <div class="flex flex-wrap items-center gap-3">
              <a-input
                v-model:value="draft.name"
                placeholder="规则名称，例如「收藏所有 Python 相关」"
                class="max-w-sm"
                size="small"
              />
              <label class="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
                <a-switch v-model:checked="draft.enabled" size="small" />
                启用
              </label>
            </div>

            <div class="space-y-2">
              <div class="text-xs font-medium text-[var(--text-secondary)]">当满足</div>
              <div
                v-for="(condition, index) in draft.conditions"
                :key="index"
                class="flex flex-wrap items-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-3 py-2"
              >
                <a-select
                  v-if="index > 0"
                  v-model:value="condition.logic"
                  :options="[
                    { value: 'and', label: '且' },
                    { value: 'or', label: '或' },
                  ]"
                  size="small"
                  class="w-16"
                />
                <a-select
                  :value="condition.field"
                  :options="
                    (meta?.fields ?? []).map((field) => ({
                      value: field,
                      label: fieldLabel(field),
                    }))
                  "
                  size="small"
                  class="w-32"
                  @change="(value: unknown) => onFieldChange(draft, index, String(value))"
                />
                <a-select
                  v-model:value="condition.operator"
                  :options="conditionOperatorOptions(condition.field)"
                  size="small"
                  class="w-28"
                />
                <a-select
                  v-if="isBoolField(condition.field)"
                  :value="boolValue(condition)"
                  :options="[
                    { value: 'true', label: '是' },
                    { value: 'false', label: '否' },
                  ]"
                  size="small"
                  class="w-24"
                  @change="(value: unknown) => setBoolValue(condition, value)"
                />
                <a-input
                  v-else
                  :value="valuesText(condition)"
                  :placeholder="isDateField(condition.field) ? '2026-01-01' : '多个值用逗号分隔'"
                  size="small"
                  class="min-w-40 flex-1"
                  @change="(event: Event) => setValuesText(condition, (event.target as HTMLInputElement).value)"
                />
                <a-tooltip title="取反">
                  <a-switch
                    :checked="condition.negate"
                    size="small"
                    checked-children="非"
                    un-checked-children="非"
                    @change="(value: unknown) => (condition.negate = Boolean(value))"
                  />
                </a-tooltip>
                <button
                  type="button"
                  class="rounded-lg p-1.5 text-[var(--text-muted)] transition-colors hover:bg-rose-500/10 hover:text-rose-500 spring-transition"
                  aria-label="删除条件"
                  @click="removeCondition(draft, index)"
                >
                  <DeleteOutlined class="text-xs" />
                </button>
              </div>
              <button
                type="button"
                class="text-xs font-medium text-[var(--primary-color)] hover:underline spring-transition"
                @click="addCondition(draft)"
              >
                + 添加条件
              </button>
            </div>

            <div class="space-y-2">
              <div class="text-xs font-medium text-[var(--text-secondary)]">则执行</div>
              <a-select
                v-model:value="draft.actions"
                mode="multiple"
                :options="
                  availableActions.map((action) => ({
                    value: action,
                    label: actionLabel(action),
                  }))
                "
                placeholder="选择动作，可多选"
                size="small"
                class="w-full max-w-md"
              />
            </div>

            <div class="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-subtle)] pt-3">
              <label class="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
                <a-switch v-model:checked="draft.applyToExisting" size="small" />
                同时补应用到已有文章（最多 2000 篇）
              </label>
              <a-button type="primary" size="small" :loading="saving" @click="createRule">
                <template #icon><ThunderboltOutlined /></template>
                创建规则
              </a-button>
            </div>
          </div>
        </section>

        <!-- 规则列表 -->
        <section class="space-y-3">
          <a-empty v-if="!loading && rules.length === 0" description="还没有规则">
            <template #description>
              <span class="text-xs text-[var(--text-muted)]">
                在上方创建第一条，例如「标题包含 招聘 → 隐藏」
              </span>
            </template>
          </a-empty>

          <article
            v-for="(rule, index) in rules"
            :key="rule.id"
            class="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] shadow-xs transition-shadow"
            :class="expandedId === rule.id ? 'shadow-card' : ''"
          >
            <header class="flex items-start gap-3 px-4 py-3">
              <div class="mt-0.5 flex shrink-0 flex-col gap-1">
                <button
                  type="button"
                  class="rounded p-0.5 text-[var(--text-muted)] transition-colors hover:text-[var(--text-primary)] disabled:opacity-30"
                  :disabled="index === 0"
                  aria-label="上移"
                  @click="move(index, -1)"
                >
                  <ArrowUpOutlined class="text-[10px]" />
                </button>
                <button
                  type="button"
                  class="rounded p-0.5 text-[var(--text-muted)] transition-colors hover:text-[var(--text-primary)] disabled:opacity-30"
                  :disabled="index === rules.length - 1"
                  aria-label="下移"
                  @click="move(index, 1)"
                >
                  <ArrowDownOutlined class="text-[10px]" />
                </button>
              </div>

              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="text-sm font-semibold" :class="rule.enabled ? '' : 'text-[var(--text-muted)] line-through'">
                    {{ rule.name }}
                  </span>
                  <span
                    v-if="index === 0"
                    class="rounded-full bg-[var(--primary-color)]/10 px-2 py-0.5 text-[10px] font-semibold text-[var(--primary-color)]"
                  >
                    最高优先级
                  </span>
                </div>
                <p class="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
                  {{ summaryOf(rule) }}
                </p>
                <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
                  <span
                    v-for="action in rule.actions"
                    :key="action"
                    class="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-secondary)]"
                  >
                    {{ actionLabel(action) }}
                  </span>
                </div>
              </div>

              <div class="flex shrink-0 items-center gap-1.5">
                <a-switch
                  :checked="rule.enabled"
                  size="small"
                  @change="(value: unknown) => toggleEnabled(rule, Boolean(value))"
                />
                <a-button size="small" @click="startEdit(rule)">编辑</a-button>
                <a-tooltip title="把这条规则补应用到已有文章">
                  <a-button size="small" @click="applyToHistory(rule)">
                    <template #icon><PlayCircleOutlined /></template>
                  </a-button>
                </a-tooltip>
                <a-popconfirm title="删除这条规则？" ok-text="删除" cancel-text="取消" @confirm="removeRule(rule)">
                  <a-button size="small" danger>
                    <template #icon><DeleteOutlined /></template>
                  </a-button>
                </a-popconfirm>
              </div>
            </header>

            <!-- 编辑区 -->
            <div
              v-if="expandedId === rule.id"
              class="space-y-3 border-t border-[var(--border-subtle)] px-4 py-3"
            >
              <a-input v-model:value="editDraft.name" size="small" class="max-w-sm" />

              <div class="space-y-2">
                <div
                  v-for="(condition, condIndex) in editDraft.conditions"
                  :key="condIndex"
                  class="flex flex-wrap items-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-sunken)] px-3 py-2"
                >
                  <a-select
                    v-if="condIndex > 0"
                    v-model:value="condition.logic"
                    :options="[
                      { value: 'and', label: '且' },
                      { value: 'or', label: '或' },
                    ]"
                    size="small"
                    class="w-16"
                  />
                  <a-select
                    :value="condition.field"
                    :options="
                      (meta?.fields ?? []).map((field) => ({
                        value: field,
                        label: fieldLabel(field),
                      }))
                    "
                    size="small"
                    class="w-32"
                    @change="(value: unknown) => onFieldChange(editDraft, condIndex, String(value))"
                  />
                  <a-select
                    v-model:value="condition.operator"
                    :options="conditionOperatorOptions(condition.field)"
                    size="small"
                    class="w-28"
                  />
                  <a-select
                    v-if="isBoolField(condition.field)"
                    :value="boolValue(condition)"
                    :options="[
                      { value: 'true', label: '是' },
                      { value: 'false', label: '否' },
                    ]"
                    size="small"
                    class="w-24"
                    @change="(value: unknown) => setBoolValue(condition, value)"
                  />
                  <a-input
                    v-else
                    :value="valuesText(condition)"
                    size="small"
                    class="min-w-40 flex-1"
                    @change="(event: Event) => setValuesText(condition, (event.target as HTMLInputElement).value)"
                  />
                  <a-switch
                    :checked="condition.negate"
                    size="small"
                    checked-children="非"
                    un-checked-children="非"
                    @change="(value: unknown) => (condition.negate = Boolean(value))"
                  />
                  <button
                    type="button"
                    class="rounded-lg p-1.5 text-[var(--text-muted)] transition-colors hover:bg-rose-500/10 hover:text-rose-500"
                    aria-label="删除条件"
                    @click="removeCondition(editDraft, condIndex)"
                  >
                    <DeleteOutlined class="text-xs" />
                  </button>
                </div>
                <button
                  type="button"
                  class="text-xs font-medium text-[var(--primary-color)] hover:underline"
                  @click="addCondition(editDraft)"
                >
                  + 添加条件
                </button>
              </div>

              <a-select
                v-model:value="editDraft.actions"
                mode="multiple"
                :options="
                  availableActions.map((action) => ({
                    value: action,
                    label: actionLabel(action),
                  }))
                "
                size="small"
                class="w-full max-w-md"
              />

              <div class="flex items-center justify-end gap-2">
                <a-button size="small" @click="cancelEdit">取消</a-button>
                <a-button type="primary" size="small" :loading="saving" @click="saveEdit">
                  保存
                </a-button>
              </div>
            </div>
          </article>
        </section>
      </div>
    </main>
  </div>
</template>
