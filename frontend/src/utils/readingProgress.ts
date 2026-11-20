/**
 * 阅读位置记忆：记住每篇文章读到哪儿。
 *
 * 存的是「已滚过的比例」而不是像素。字号、行距、三栏宽度、窗口大小任何一个
 * 变了，像素值就指到别的段落去了，比例还落在同一段——在这个可以拖列宽、
 * 可以调字号的界面里，重新排版是常态而不是例外。
 *
 * 两头都不记：开头本来就从开头看，末尾说明已经读完，下次打开该从头读，
 * 停在文末反而像是「没动过」。所以只有中间那段才值得记。
 *
 * 只写 localStorage：这是「这台设备的这个浏览器读到哪儿」，跟着账号同步到
 * 手机上既没意义，也会把桌面读到一半的位置搬到手机上。
 */

const KEY = 'airss.reading.progress.v1'

/** 最多记这么多篇，超出按最久没读的淘汰——长期使用不会把 localStorage 撑爆 */
const MAX_ENTRIES = 300

/** 低于这个比例当作还在开头，不记 */
const MIN_RATIO = 0.02

/** 高于这个比例当作读完，不记 */
const MAX_RATIO = 0.98

interface Entry {
  /** 0~1 的滚动比例 */
  ratio: number
  /** 最后一次读到的时刻，淘汰时按它排队 */
  at: number
}

type Store = Record<string, Entry>

function readAll(): Store {
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as unknown
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {}
    const out: Store = {}
    for (const [id, value] of Object.entries(parsed as Record<string, unknown>)) {
      const entry = value as Partial<Entry> | null
      if (!entry || typeof entry.ratio !== 'number' || typeof entry.at !== 'number') continue
      if (!Number.isFinite(entry.ratio) || !Number.isFinite(entry.at)) continue
      out[id] = { ratio: entry.ratio, at: entry.at }
    }
    return out
  } catch {
    return {}
  }
}

function writeAll(store: Store): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(store))
  } catch {
    // 隐私模式或配额满：进度记不住不影响阅读本身
  }
}

/** 读到哪儿；没记过或者已经在头尾就返回 null */
export function readProgress(articleId: number): number | null {
  const entry = readAll()[String(articleId)]
  if (!entry) return null
  if (entry.ratio < MIN_RATIO || entry.ratio > MAX_RATIO) return null
  return entry.ratio
}

/**
 * 记下读到哪儿。
 *
 * 落在头尾时会顺手把旧记录删掉：从文末返回列表再打开，期望的是从头看，
 * 而不是又被弹回文末。
 */
export function saveProgress(articleId: number, ratio: number): void {
  if (!Number.isFinite(ratio)) return
  const store = readAll()
  const key = String(articleId)

  if (ratio < MIN_RATIO || ratio > MAX_RATIO) {
    if (!(key in store)) return
    delete store[key]
    writeAll(store)
    return
  }

  store[key] = { ratio: Math.round(ratio * 1000) / 1000, at: Date.now() }

  const keys = Object.keys(store)
  if (keys.length > MAX_ENTRIES) {
    keys
      .sort((a, b) => store[a]!.at - store[b]!.at)
      .slice(0, keys.length - MAX_ENTRIES)
      .forEach((stale) => delete store[stale])
  }

  writeAll(store)
}
