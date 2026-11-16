/*
 * Service Worker：让已加载过的文章在断网时还能读。
 *
 * 三类请求策略不同，按"内容变不变"来分：
 * - 静态资源（/assets/*，文件名带内容哈希）：cache-first，命中即用，永不回源。
 * - 正文接口（/api/articles/:id/content）：stale-while-revalidate，先给缓存再后台更新，
 *   断网时至少还能显示上次读到的正文。
 * - 其它接口：network-first，失败回落到缓存；不缓存 POST/PATCH/DELETE，
 *   写操作必须真正到达后端，不能假装成功。
 * - 导航请求：network-first，失败回落到缓存的 index.html，这样离线时
 *   应用外壳仍能启动，再由界面提示"这篇没缓存"。
 *
 * 版本号写在 CACHE 前缀里。改策略时必须换版本，否则老 SW 会继续用旧缓存。
 */

const VERSION = 'v2'
const SHELL_CACHE = `airss-shell-${VERSION}`
const ASSET_CACHE = `airss-assets-${VERSION}`
const API_CACHE = `airss-api-${VERSION}`

/*
 * 只预缓存 manifest。
 *
 * index.html 不在这里用 cache.add 固化：它引用的是带内容哈希的 JS/CSS 文件名，
 * 一旦缓存里躺着旧的那份，每次启动都会去拉已经被删掉的旧 bundle，
 * 界面就永远停在旧版本上——这正是"改了代码但界面一点没变"的根源。
 * 新的 index.html 改为每次导航成功后顺手更新。
 */
const SHELL_URLS = ['/manifest.webmanifest']

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      // 任一外壳资源失败不该让整个安装失败，装完再补即可
      .then((cache) => Promise.allSettled(SHELL_URLS.map((url) => cache.add(url))))
      .then(() => self.skipWaiting()),
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((names) =>
        Promise.all(
          names
            .filter((name) => !name.endsWith(`-${VERSION}`))
            .map((name) => caches.delete(name)),
        ),
      )
      .then(() => self.clients.claim()),
  )
})

/** 正文接口：先给缓存，同时后台拉新。 */
async function staleWhileRevalidate(request, cacheName) {
  const cache = await caches.open(cacheName)
  const cached = await cache.match(request)
  const network = fetch(request)
    .then((response) => {
      if (response.ok) cache.put(request, response.clone())
      return response
    })
    .catch(() => null)
  return cached ?? (await network) ?? Response.error()
}

/** 其它读接口：先走网络，失败再回缓存。 */
async function networkFirst(request, cacheName) {
  const cache = await caches.open(cacheName)
  try {
    const response = await fetch(request)
    // 401/403 不缓存，否则用户重新登录后还会看到"未登录"的旧响应
    if (response.ok && response.status !== 401 && response.status !== 403) {
      cache.put(request, response.clone())
    }
    return response
  } catch (error) {
    const cached = await cache.match(request)
    if (cached) return cached
    throw error
  }
}

function isContentRequest(url) {
  return /\/api\/articles\/\d+\/content$/.test(url.pathname)
}

function isAsset(url) {
  return url.pathname.startsWith('/assets/') || /\.(png|svg|ico|webmanifest|woff2?)$/.test(url.pathname)
}

self.addEventListener('fetch', (event) => {
  const { request } = event
  if (request.method !== 'GET') return

  const url = new URL(request.url)
  if (url.origin !== self.location.origin) return

  // 轮询接口不能缓存：拿到旧序号会以为"没变化"，界面就再也不刷新了
  if (url.pathname === '/api/changes') return

  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request)
        .then((response) => {
          // 顺手把最新的 index.html 存进外壳缓存，供断网时回落
          if (response.ok) {
            const copy = response.clone()
            caches.open(SHELL_CACHE).then((cache) => cache.put('/index.html', copy))
          }
          return response
        })
        .catch(async () => {
          const cache = await caches.open(SHELL_CACHE)
          return (await cache.match('/index.html')) ?? Response.error()
        }),
    )
    return
  }

  if (isContentRequest(url)) {
    event.respondWith(staleWhileRevalidate(request, API_CACHE))
    return
  }

  if (url.pathname.startsWith('/api/')) {
    event.respondWith(networkFirst(request, API_CACHE))
    return
  }

  if (isAsset(url)) {
    event.respondWith(
      caches.open(ASSET_CACHE).then(async (cache) => {
        const cached = await cache.match(request)
        if (cached) return cached
        const response = await fetch(request)
        if (response.ok) cache.put(request, response.clone())
        return response
      }),
    )
  }
})
