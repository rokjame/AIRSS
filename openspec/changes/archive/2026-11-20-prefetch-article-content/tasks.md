# Tasks

## 1. 后端：正文接口的本地只读模式

- [x] 1.1 在 `airss/api/article_routes.py` 的 `get_article_content` 增加 `local_only: bool = False` 查询参数，并把 `airss/api/article_routes.py:327` 的判断改为 `if not local_only and (force or feed_content.needs_full_text(stored))`；验证：以 `local_only=true` 请求一篇库内无正文的文章，返回 `available=false` 且未产生任何出站请求（可用缩进日志或 `httpx` MockTransport 断言之）。
- [x] 1.2 确认 `local_only=true` 且库内无正文时**不写入失败记录**；验证：请求前后查 `article_contents` 该 article_id 的行数不变，且 `error` 字段未被写入。
- [x] 1.3 为上述两条补后端测试（`tests/test_article_routes.py` 或既有对应测试文件）：本地有正文时 local_only 直接返回且 mock 的抓取函数零调用；本地无正文时 local_only 返回空且不写错误行；不传参数时行为与改动前一致。验证：`pytest tests/ -q -k "local_only or content"` 全绿。

## 2. 前端：正文缓存

- [x] 2.1 新建 `frontend/src/utils/contentCache.ts`，导出 `get(id)`、`set(id, content)`、`has(id)`、`clear()`，内部 `Map` 维护访问序，容量上限 40，超出时淘汰最久未访问项；验证：新建 `frontend/src/__tests__/content-cache.spec.ts`，覆盖写入/命中/容量淘汰/访问序提升/清空，`npx vitest run src/__tests__/content-cache.spec.ts` 全绿。
- [x] 2.2 在 `frontend/src/api.ts` 的 `articleContent` 增加可选 `localOnly` 参数（拼 `local_only=true`），保持 `force` 参数向后兼容；验证：单测断言生成的 URL 在两种参数组合下都正确。
- [x] 2.3 `frontend/src/views/ReadingView.vue` 的 `open()` 改为先查缓存：命中则不置空 `content`、不进入 loading，`markRead` 改为不阻塞（`void`）；未命中保持原流程。验证：手动在浏览器点开一篇、返回、再点开，第二次不出现骨架屏且 Network 面板无 `/content` 请求。
- [x] 2.4 `handleFetchFullContent` 成功取得正文后写入缓存；登出流程调用 `clear()`。验证：手动重新抓取后再次打开该篇显示新正文；登出后重新登录点开同一篇会重新请求。

## 3. 前端：列表空闲预取

- [x] 3.1 新建 `frontend/src/utils/prefetch.ts`（或并入 `contentCache.ts` 的调度部分），提供 `scheduleIdlePrefetch(ids)`：用 `requestIdleCallback`（无则 `setTimeout(…, 300)`）逐条以 `local_only` 请求，命中写入缓存，未命中静默跳过；验证：单测注入假 `requestIdleCallback` 与假 api，断言只对前 5 条发起请求、未命中不写缓存。
- [x] 3.2 在 `stores/feed.ts` 的 `loadArticles` / `loadMore` 完成后调用 `scheduleIdlePrefetch`，并在 `setView` 切换视图时作废旧视图的待执行任务；验证：单测断言切换视图后旧任务不再写缓存；浏览器中滚动加载一页后 Network 出现最多 5 个带 `local_only=true` 的请求且无外站访问。

## 4. 前端：悬停预取

- [x] 4.1 在 `frontend/src/components/ArticleList.vue` 的文章行上增加 `@mouseenter` / `@mouseleave`（`ui.isMobile` 为真时不绑定），150ms 延时后触发完整正文获取并写入缓存，移开清除计时器；验证：单测断言阈值内移出不发请求、达到阈值发一次请求、已有缓存时不发。
- [x] 4.2 为悬停预取加节流：同时最多 2 个在途，其余排队；超过 5s 的请求放弃且不写缓存；验证：单测断言并发不超上限、超时结果被丢弃。
- [x] 4.3 确认悬停预取不改变行的点击行为（点击仍走 `open()`，命中缓存即时渲染）；验证：浏览器中悬停一行后点击，正文立即出现。（实测：悬停 4072 → 外抓 1 次写入缓存；点击同一行 → 零请求、无骨架屏、正文直出）

## 5. 集成验证

- [x] 5.1 全量前端检查：`npx vue-tsc --noEmit` 退出码 0，`npx vitest run` 全绿。（31 files / 222 passed）
- [x] 5.2 全量后端检查：`pytest -q` 全绿。（993 passed）
- [x] 5.3 真机验证自动行为不外抓：打开列表并停留、滚动、切换视图，后端日志中除用户点击与悬停外的文章不产生外站抓取。（实测首屏只发 5 个 `local_only=true`，其余 0 个普通请求；滚动不产生请求）
- [x] 5.4 真机验证体验目标：连续打开同一篇 3 次，第 2、3 次无 `/content` 请求、无骨架屏；打开列表顶部未读过的文章时，若悬停过则即时渲染。（实测连开 3 次全零请求；悬停 4072 抓取入缓存后点击零请求）

## Workflow follow-up

- 实施完成后按项目评审要求归档该 change。
