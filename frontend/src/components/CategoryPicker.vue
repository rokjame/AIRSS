<script setup lang="ts">
/**
 * 分类输入框：可以照旧手打新路径，也可以从已有分类里挑一个。
 *
 * 没用 a-select：分类是一段「路径」，用户经常要在已有层级下再追加一级
 * （技术/AI → 技术/AI/大模型）。下拉选择器只能从列表里挑一个完整项，
 * 反而挡住输入。原生 input 加一层自绘列表，两种用法都在。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    modelValue: string
    /** 已有的分类完整路径，按树里的 fullPath 传进来 */
    suggestions: string[]
    placeholder?: string
    /** 输入框自己的尺寸类名，两个调用点的宽度不同 */
    inputClass?: string
    /** 外层容器的布局类名 */
    wrapClass?: string
    /** 落到 input 与候选列表上的 data-testid 前缀 */
    testid?: string
  }>(),
  { placeholder: '分类分组 (可选)', inputClass: '', wrapClass: '' },
)

const emit = defineEmits<{ 'update:modelValue': [string] }>()

const open = ref(false)
const active = ref(-1)
const rootEl = ref<HTMLElement | null>(null)

/**
 * 这次聚焦后用户有没有动过键盘。
 *
 * 编辑已有订阅时输入框里已经填着「技术/AI」，如果拿它当过滤词，
 * 一聚焦就只剩这一条，等于选不了别的分组——正是要修的那个毛病。
 * 所以未动过键盘时列全部候选，一旦开始输入才按输入内容收窄。
 */
const typed = ref(false)

const query = computed(() => props.modelValue.trim())

/** 已经存在这个分类时就不用再提示「新建」 */
const isNew = computed(() => typed.value && query.value.length > 0 && !props.suggestions.includes(query.value))

/**
 * 候选列表。
 *
 * 新建项永远排在最后，不吃掉第一行的位置，避免误按回车建出一个错名字。
 */
const options = computed<string[]>(() => {
  const q = typed.value ? query.value.toLowerCase() : ''
  const hits = q
    ? props.suggestions.filter((item) => item.toLowerCase().includes(q))
    : [...props.suggestions]
  if (isNew.value) hits.push(query.value)
  return hits
})

const visible = computed(() => (open.value ? options.value : []))

function onInput(event: Event): void {
  const value = (event.target as HTMLInputElement).value
  emit('update:modelValue', value)
  typed.value = true
  open.value = true
  active.value = -1
}

function onFocus(): void {
  typed.value = false
  open.value = true
  active.value = -1
}

/**
 * 选完一项后输入框还留着焦点，再点它不会再触发 focus。
 * 这里补一次，让人能连续改主意。
 */
function onClick(): void {
  if (open.value) return
  typed.value = false
  open.value = true
  active.value = -1
}

function pick(value: string): void {
  emit('update:modelValue', value)
  open.value = false
  active.value = -1
  typed.value = false
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    open.value = false
    active.value = -1
    return
  }
  // 关闭状态下回车要留给表单提交，不能在这里吞掉
  if (!open.value || visible.value.length === 0) return
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    const step = event.key === 'ArrowDown' ? 1 : -1
    const total = visible.value.length
    active.value = (active.value + step + total) % total
    return
  }
  if (event.key === 'Enter') {
    const hit = visible.value[active.value]
    if (hit === undefined) return
    event.preventDefault()
    pick(hit)
  }
}

function onPointerDown(event: PointerEvent): void {
  if (!open.value) return
  const target = event.target as Node | null
  if (target && rootEl.value?.contains(target)) return
  open.value = false
  active.value = -1
}

watch(open, (next) => {
  if (next) document.addEventListener('pointerdown', onPointerDown)
  else document.removeEventListener('pointerdown', onPointerDown)
})

onBeforeUnmount(() => document.removeEventListener('pointerdown', onPointerDown))
</script>

<template>
  <div ref="rootEl" class="relative" :class="wrapClass">
    <input
      :value="modelValue"
      type="text"
      :placeholder="placeholder"
      :data-testid="testid"
      autocomplete="off"
      :class="inputClass"
      @input="onInput"
      @focus="onFocus"
      @click="onClick"
      @keydown="onKeydown"
    />
    <ul
      v-if="visible.length > 0"
      class="absolute left-0 right-0 top-full z-30 mt-1.5 max-h-56 overflow-y-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface-raised)] p-1 shadow-[var(--shadow-card)]"
      :data-testid="testid ? `${testid}-options` : undefined"
      role="listbox"
    >
      <li
        v-for="(item, i) in visible"
        :key="item"
        role="option"
        :aria-selected="i === active"
        class="cursor-pointer truncate rounded-lg px-2.5 py-1.5 text-xs spring-transition"
        :class="
          i === active
            ? 'bg-[var(--bg-surface-sunken)] text-[var(--text-primary)]'
            : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-sunken)] hover:text-[var(--text-primary)]'
        "
        :data-testid="testid ? `${testid}-option-${i}` : undefined"
        @mousedown.prevent="pick(item)"
      >
        <span v-if="isNew && i === visible.length - 1" class="text-[var(--text-muted)]">新建「</span>
        <span>{{ item }}</span>
        <span v-if="isNew && i === visible.length - 1" class="text-[var(--text-muted)]">」</span>
      </li>
    </ul>
  </div>
</template>
