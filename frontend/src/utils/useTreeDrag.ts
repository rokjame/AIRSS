/**
 * 树形拖拽的接线：把前端的落点提示与后端的落盘请求串起来。
 *
 * 逻辑本身（怎么算新顺序）在 utils/dragTree.ts，全是纯函数；
 * 这里只负责持有一份拖拽状态、算差额、提交与失败提示。
 */

import { ref } from 'vue'
import { message } from 'ant-design-vue'

import { ApiError } from '@/api'
import { useFeedStore } from '@/stores/feed'
import { buildSubscriptionTree } from '@/utils/category'
import {
  flattenTree,
  planMove,
  sameLayout,
  type DragSource,
  type DropTarget,
  type LayoutItem,
} from '@/utils/dragTree'

export function useTreeDrag() {
  const feeds = useFeedStore()

  const source = ref<DragSource | null>(null)
  const hint = ref<DropTarget | null>(null)
  /** 正在提交一次拖拽：期间不接受新的拖放，避免两次布局交叉 */
  const saving = ref(false)

  function currentLayout(): LayoutItem[] {
    const { tree, uncategorized } = buildSubscriptionTree(
      feeds.subscriptions || [],
      feeds.unreadByFeed || {},
    )
    return flattenTree(tree, uncategorized)
  }

  function start(payload: DragSource): void {
    if (saving.value) return
    source.value = payload
    hint.value = null
  }

  /** 鼠标在某个落点上移动：只换提示，不落盘 */
  function hover(target: DropTarget | null): void {
    if (!source.value) return
    hint.value = target
  }

  function end(): void {
    source.value = null
    hint.value = null
  }

  async function drop(target: DropTarget): Promise<void> {
    const from = source.value
    if (!from || saving.value) return

    const before = currentLayout()
    const after = planMove(before, from, target)
    end()
    if (!after || sameLayout(before, after)) return

    saving.value = true
    try {
      await feeds.applyLayout(after)
    } catch (err) {
      message.error(err instanceof ApiError ? err.message : '移动失败')
    } finally {
      saving.value = false
    }
  }

  return { source, hint, saving, start, hover, end, drop }
}
