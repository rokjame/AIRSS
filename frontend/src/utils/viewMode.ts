import type { Subscription } from '@/api'
import type { ReaderViewMode } from '@/stores/settings'

/**
 * 计算某个源实际使用的打开方式。
 *
 * 订阅上的 view_mode 是覆盖值，空串表示跟随全局默认；这样绝大多数源
 * 只需要一处全局设置，个别排版特别的源（例如正文抽取效果差的站点）
 * 再单独钉成原网页模式。
 *
 * 抽成纯函数是因为阅读器和工具栏都要用，且工具栏切换时要先知道
 * "当前实际是哪种模式"才能翻转。
 */
export function resolveViewMode(
  subscriptions: Subscription[],
  feedId: number,
  globalMode: ReaderViewMode,
): ReaderViewMode {
  const override = subscriptions.find((item) => item.feed_id === feedId)?.view_mode
  if (override === 'rendered' || override === 'webpage') return override
  return globalMode
}

/** 该源是否设置了自己的打开方式（用于提示文案区分源级与全局）。 */
export function hasViewModeOverride(
  subscriptions: Subscription[],
  feedId: number,
): boolean {
  const override = subscriptions.find((item) => item.feed_id === feedId)?.view_mode
  return override === 'rendered' || override === 'webpage'
}
