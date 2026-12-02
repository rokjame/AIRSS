/**
 * 后端接口封装。
 *
 * 一条约定：所有错误都统一成 `ApiError`，带上后端 `detail` 的中文文案。
 * 界面直接展示这条文案即可，不必为每个状态码写分支。
 */

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function request<T>(
  path: string,
  init: RequestInit & { json?: unknown } = {},
): Promise<T> {
  const { json, headers, ...rest } = init
  const finalHeaders = new Headers(headers)
  const body: BodyInit | null = json !== undefined ? JSON.stringify(json) : (rest.body ?? null)
  if (json !== undefined) finalHeaders.set('Content-Type', 'application/json')

  let response: Response
  try {
    response = await fetch(path, { ...rest, headers: finalHeaders, body })
  } catch {
    // 断网与后端未启动都会走到这里，给出可操作的提示
    throw new ApiError(0, '网络不可用，请检查连接后重试')
  }

  if (response.status === 204) {
    return undefined as T
  }

  const text = await response.text()
  let payload: unknown = null
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      payload = text
    }
  }

  if (!response.ok) {
    const detail =
      payload && typeof payload === 'object' && 'detail' in payload
        ? String((payload as { detail: unknown }).detail)
        : `请求失败（${response.status}）`
    throw new ApiError(response.status, detail)
  }
  return payload as T
}

export const http = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, json?: unknown) => request<T>(path, { method: 'POST', json }),
  patch: <T>(path: string, json?: unknown) => request<T>(path, { method: 'PATCH', json }),
  put: <T>(path: string, json?: unknown) => request<T>(path, { method: 'PUT', json }),
  delete: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
  upload: <T>(path: string, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<T>(path, { method: 'POST', body: form })
  },
}

// ---------- 类型 ----------

export interface User {
  id: number
  email: string
  display_name: string
  role: string
}

export interface AuthStatus {
  authenticated: boolean
  user: User | null
  registration_open: boolean
  needs_setup: boolean
}

export interface Article {
  id: number
  feed_id: number
  feed_title: string
  title: string
  url: string | null
  author: string | null
  published_at: string
  published_exact: boolean
  image_url: string | null
  audio_url: string | null
  summary: string | null
  is_read: boolean
  is_favorite: boolean
  is_read_later: boolean
  is_hidden: boolean
  /** 抽取出的标签。列表页据此支持点标签筛选，但标签不进入导航 */
  tags?: string[]
}

export interface ArticleContent {
  available: boolean
  html: string | null
  text: string | null
  source: string
  fetched_at: string
  error: string | null
}

export interface ArticleDetail extends Article {
  content: ArticleContent | null
}

export interface ArticlePage {
  articles: Article[]
  next_cursor: string | null
  has_more: boolean
  page_size: number
}

export interface UnreadCounts {
  total: number
  feeds: { feed_id: number; unread_count: number }[]
  categories: string[]
}

export interface Feed {
  id: number
  url: string
  title: string
  link: string | null
  image_url: string | null
  description: string | null
  source_type: string
  visibility: string
  owner_id: number | null
  listed: boolean
  last_success_at: string | null
  last_error: string | null
  failure_count: number
}

export interface Subscription {
  feed_id: number
  category: string
  position: number
  custom_title: string | null
  unread_count: number
  created_at: string
  /** '' = 跟随全局设置；'rendered' / 'webpage' = 该源自己的打开方式 */
  view_mode: string
  feed: Feed
}

export interface SubscriptionList {
  subscriptions: Subscription[]
  categories: string[]
}

export interface CatalogItem {
  subscribed: boolean
  feed: Feed
}

export interface Changes {
  article_seq: number
  user_seq: number
  unread_total: number
}

export interface AiStatus {
  enabled: boolean
  supports_embeddings: boolean
  target_language: string
  chat_model?: string
  configured_models?: string[]
}

export interface AiSkill {
  id: string
  name: string
  category: string
  tagline: string
  description: string
  contexts: string[]
  default_contexts: string[]
  output_sections: string[]
  quick_prompts: string[]
  version: string
}

export interface AiSkillsResponse {
  skills: AiSkill[]
  default_by_context: Record<string, string>
}

export interface AiModelsSwitchResponse {
  enabled: boolean
  current: string
  configured_models: string[]
  gateway_models: string[]
  models: string[]
  source: string
  message: string
}

export interface StreamCitation {
  index: number
  text: string
  title?: string
  article_id?: number | null
  document_id?: number | null
  document_title?: string
  chunk_id?: number
  seq?: number
}

export interface AiTextResult {
  enabled: boolean
  text: string
  model: string
  cached: boolean
  truncated: boolean
  reason: string
}

export interface AiCitation {
  index: number
  text: string
}

export interface AiAnswer {
  enabled: boolean
  answer: string
  model: string
  reason: string
  citations: AiCitation[]
}

export interface KbDocument {
  id: number
  title: string
  source_type: string
  origin: string | null
  reason: string
  article_id: number | null
  byte_size: number
  created_at: string
  chunk_count: number
}

export interface KbDocumentList {
  enabled: boolean
  reason: string
  documents: KbDocument[]
  total: number
  capacity: number
  chunks: number
}

export interface KbHit {
  document_id: number
  document_title: string
  source_type: string
  article_id: number | null
  chunk_id: number
  seq: number
  text: string
  score: number
}

export interface KbSearchResult {
  enabled: boolean
  reason: string
  hits: KbHit[]
}

export interface KbCitation {
  index: number
  document_id: number
  document_title: string
  article_id: number | null
  chunk_id: number
  seq: number
  text: string
}

export interface KbAnswer {
  enabled: boolean
  reason: string
  answer: string
  model: string
  citations: KbCitation[]
}

export interface KbChunk {
  id: number
  seq: number
  text: string
  token_count: number
  embedded: boolean
}

export interface Job {
  id: number
  kind: string
  status: string
  progress: number
  total: number
  result: unknown
  error: string
  created_at: string
  updated_at: string
}

export interface UsageFeature {
  feature: string
  calls: number
  input_tokens: number
  output_tokens: number
  cost_micros: number
}

export interface UsageReport {
  month_spent_micros: number
  limit_micros: number
  features: UsageFeature[]
  days: Record<string, unknown>[]
}

export interface AiAdminModelSettings {
  default: string
  summary: string
  translate: string
  chat: string
  embedding: string
}

export interface AiAdminConfig {
  provider: string
  base_url: string
  api_key: string
  api_key_set: boolean
  models: AiAdminModelSettings
  auto_translate_titles: boolean
  target_language: string
  monthly_budget_micros: number
  tagging_enabled: boolean
  tagging_interval_minutes: number
  tagging_max_per_run: number
  tagging_daily_limit: number
  tagging_pending: number
  configured: boolean
  supports_embeddings: boolean
}

export interface AiAdminConfigUpdate {
  provider?: string
  base_url?: string
  api_key?: string
  clear_api_key?: boolean
  models?: Partial<AiAdminModelSettings>
  auto_translate_titles?: boolean
  target_language?: string
  monthly_budget_micros?: number
  tagging_enabled?: boolean
  tagging_interval_minutes?: number
  tagging_max_per_run?: number
  tagging_daily_limit?: number
}

export interface AiTestResponse {
  ok: boolean
  model?: string
  message?: string
}

export interface AiModelsRequest {
  provider?: string
  base_url?: string
  api_key?: string
  clear_api_key?: boolean
}

export interface AiTestRequest extends AiModelsRequest {
  model?: string
}

export interface AiModelsResponse {
  ok: boolean
  models: string[]
  message?: string
}

export interface ReindexResponse {
  embedded: number
  failed: number
  pending: number
  reason: string
}

export interface AdminSettings {
  registration_open: boolean
  user_count: number
}

/** 服务端登记的一个设置项。`kind` 决定该渲染哪种控件。 */
export interface SettingItem {
  key: string
  kind: 'bool' | 'int' | 'float' | 'str' | 'json'
  default: unknown
  label: string
  description: string
  category: string
  minimum: number | null
  maximum: number | null
  read_only: boolean
  /** 已有专属界面（带预估、预览等更合适的交互），通用设置表跳过它。 */
  dedicated_ui: boolean
  value: unknown
}

export interface SettingsSnapshot {
  settings: SettingItem[]
}

export interface CleanupConfig {
  enabled: boolean
  content_retention_days: number
  article_retention_days: number
}

export interface CleanupReport {
  run_at: string
  dry_run: boolean
  contents_deleted: number
  articles_deleted: number
  protected_articles: number
  cleanable_contents: number
  bytes_before: number
  bytes_after: number
  freed_bytes: number
  vacuumed: boolean
}

export interface CleanupStats {
  config: CleanupConfig
  db_size_bytes: number
  cleanable_contents: number
  protected_articles: number
  last_run_at: string | null
  last_report: CleanupReport | null
}

export interface DiscoveredFeed {
  url: string
  title: string
  entry_count: number
  /** direct=地址本身就是源，link=网页声明的，path=常见路径猜到的 */
  via: 'direct' | 'link' | 'path'
}

export interface MediaConfig {
  enabled: boolean
  max_size_mb: number
  max_age_days: number
}

export interface MediaStats extends MediaConfig {
  used_bytes: number
  file_count: number
}

export interface OpmlImportResult {
  imported: number
  skipped: number
  failed: number
}

// ---------- 阅读统计与报告 ----------

export interface ReadingBucket {
  bucket: string
  reads: number
}

export interface ReadingFeedSlice {
  feed_id: number
  feed_title: string
  reads: number
}

export interface ReadingStats {
  period: string
  offset: number
  label: string
  start: string | null
  end: string
  reads: number
  articles: number
  feeds: number
  active_days: number
  series: ReadingBucket[]
  by_feed: ReadingFeedSlice[]
  by_hour: number[]
  unread_backlog: number
  can_navigate: boolean
  has_previous: boolean
  has_next: boolean
  tz_minutes: number
}

export interface ReadingReportSource {
  id: number
  article_id: number
  title: string
  url: string | null
  feed: string
  kind: 'cached' | 'rss_excerpt' | 'missing'
  characters: number
  truncated: boolean
}

export interface ReadingReportTopic {
  title: string
  summary: string
  source_ids: number[]
}

export interface ReadingReportOrder {
  source_id: number
  reason: string
}

export interface ReadingReport {
  overview: string
  topics: ReadingReportTopic[]
  reading_order: ReadingReportOrder[]
  caveats: string[]
  sources: ReadingReportSource[]
}

// ---------- 应用内通知 ----------

export interface NotificationItem {
  id: number
  kind: string
  level: 'info' | 'warning' | 'error'
  title: string
  detail: string
  link: string | null
  created_at: string
  read: boolean
}

export interface NotificationList {
  items: NotificationItem[]
  next_cursor: number | null
  unread: number
}

// ---------- 应用内通知 ----------

export interface NotificationItem {
  id: number
  /** feed_failure / feed_recovered / cleanup */
  kind: string
  level: 'info' | 'warning' | 'error'
  title: string
  detail: string
  link: string | null
  created_at: string
  read: boolean
}

export interface NotificationList {
  items: NotificationItem[]
  next_cursor: number | null
  unread: number
}

export interface NotificationReadResult {
  updated: number
  unread: number
}

// ---------- 应用内通知 ----------

export interface NotificationItem {
  id: number
  kind: string
  level: 'info' | 'warning' | 'error'
  title: string
  detail: string
  link: string | null
  created_at: string
  read: boolean
}

export interface NotificationList {
  items: NotificationItem[]
  next_cursor: number | null
  unread: number
}

export interface EventArticle {
  article_id: number
  title: string
  url: string | null
  feed_id: number
  feed_title: string
  published_at: string
}export interface EventGroup {
  articles: EventArticle[]
  score: number
}

export interface EventsResult {
  enabled: boolean
  reason: string
  groups: EventGroup[]
}

// ---------- 应用内通知 ----------

export interface NotificationItem {
  id: number
  kind: string
  level: 'info' | 'warning' | 'error'
  title: string
  detail: string
  link: string | null
  created_at: string
  read: boolean
}

export interface NotificationList {
  items: NotificationItem[]
  next_cursor: number | null
  unread: number
}

export interface NotificationReadResult {
  updated: number
  unread: number
}

// ---------- 过滤规则 ----------

export interface RuleCondition {
  field: string
  operator: string
  logic: string
  negate: boolean
  values: string[]
}

export interface Rule {
  id: number
  name: string
  enabled: boolean
  position: number
  conditions: RuleCondition[]
  actions: string[]
  created_at: string
  updated_at: string
}

export interface RuleList {
  rules: Rule[]
  fields: string[]
  actions: string[]
  text_operators: string[]
  date_operators: string[]
}

export interface RulePayload {
  name: string
  conditions: RuleCondition[]
  actions: string[]
  enabled?: boolean
  apply_to_existing?: boolean
}

// ---------- 端点 ----------

export const api = {
  authStatus: () => http.get<AuthStatus>('/api/auth/status'),
  register: (email: string, password: string, display_name = '') =>
    http.post<User>('/api/auth/register', { email, password, display_name }),
  login: (email: string, password: string) =>
    http.post<User>('/api/auth/login', { email, password }),
  logout: () => http.post<void>('/api/auth/logout'),
  me: () => http.get<User>('/api/auth/me'),

  articles: (params: {
    scope?: string
    feedId?: number | null
    category?: string
    filter?: string
    cursor?: string | null
    limit?: number
    /** `exactOptionalPropertyTypes` 下显式允许 undefined：调用方常直接传 `x || undefined` */
    tag?: string | undefined
    /** `exactOptionalPropertyTypes` 下显式允许 undefined：调用方常直接传 `x || undefined` */
    q?: string | undefined
    since?: string | undefined
    until?: string | undefined
  }) => {
    const query = new URLSearchParams()
    if (params.scope) query.set('scope', params.scope)
    if (params.feedId != null) query.set('feed_id', String(params.feedId))
    if (params.category) query.set('category', params.category)
    if (params.filter) query.set('filter', params.filter)
    if (params.cursor) query.set('cursor', params.cursor)
    if (params.limit) query.set('limit', String(params.limit))
    if (params.tag) query.set('tag', params.tag)
    if (params.q) query.set('q', params.q)
    if (params.since) query.set('since', params.since)
    if (params.until) query.set('until', params.until)
    return http.get<ArticlePage>(`/api/articles?${query.toString()}`)
  },
  counts: () => http.get<UnreadCounts>('/api/articles/counts'),
  article: (id: number) => http.get<ArticleDetail>(`/api/articles/${id}`),
  articleContent: (id: number, force: boolean = false, localOnly: boolean = false) => {
    const params = new URLSearchParams()
    if (force) params.set('force', 'true')
    // local_only 只读库内正文：预取必须带它，否则会在后台替用户抓外站
    if (localOnly) params.set('local_only', 'true')
    const query = params.toString()
    return http.get<ArticleContent>(`/api/articles/${id}/content${query ? `?${query}` : ''}`)
  },
  fetchArticleFullContent: async (id: number) => {
    try {
      return await http.post<ArticleContent>(`/api/articles/${id}/fetch-content`)
    } catch (exc) {
      if (exc instanceof ApiError && (exc.status === 405 || exc.status === 404)) {
        return await http.get<ArticleContent>(`/api/articles/${id}/content?force=true`)
      }
      throw exc
    }
  },
  setState: (id: number, changes: Partial<Pick<Article, 'is_read' | 'is_favorite' | 'is_read_later' | 'is_hidden'>>) =>
    http.patch<Article & { unread_delta: number }>(`/api/articles/${id}/state`, changes),
  markAllRead: (payload: {
    scope: string
    feed_id?: number
    category?: string
    bound_article_id?: number
    bound_direction?: 'before' | 'after'
  }) => http.post<{ marked: number }>('/api/articles/mark-all-read', payload),

  subscriptions: () => http.get<SubscriptionList>('/api/subscriptions'),
  subscriptionTree: () => http.get<{ categories: Record<string, Subscription[]>; uncategorized: Subscription[] }>(
    '/api/subscriptions/tree',
  ),
  subscribe: (payload: {
    url?: string
    feed_id?: number
    category?: string
    source_type?: string
    source_config?: Record<string, unknown>
  }) => http.post<Subscription>('/api/subscriptions', payload),
  discoverFeeds: (url: string) =>
    http.post<{ candidates: DiscoveredFeed[] }>('/api/subscriptions/discover', { url }),
  updateSubscription: (
    feedId: number,
    changes: { category?: string; position?: number; custom_title?: string; view_mode?: string },
  ) => http.patch<Subscription>(`/api/subscriptions/${feedId}`, changes),
  unsubscribe: (feedId: number) => http.delete<void>(`/api/subscriptions/${feedId}`),
  renameCategory: (path: string, name: string) =>
    http.post<{ affected: number }>('/api/subscriptions/categories/rename', { path, name }),
  deleteCategory: (path: string) =>
    http.post<{ affected: number }>('/api/subscriptions/categories/delete', { path }),
  /**
   * 一次拖拽的落盘。items 的顺序就是新顺序，下标即 position。
   *
   * 拖动可能同时改归类与顺序，必须一次提交：拆成两次写会露出
   * 「已换分类但还没排序」的中间态。
   */
  applyLayout: (items: { feed_id: number; category: string }[]) =>
    http.post<{ updated: number }>('/api/subscriptions/layout', { items }),
  catalog: (q = '') => http.get<CatalogItem[]>(`/api/feeds/catalog?q=${encodeURIComponent(q)}`),
  setFeedVisibility: (feedId: number, changes: { listed?: boolean; public?: boolean }) =>
    http.patch<Feed>(`/api/feeds/${feedId}`, changes),
  deleteFeed: (feedId: number) => http.delete<void>(`/api/feeds/${feedId}`),
  refreshFeed: (feedId: number) =>
    http.post<{ ok: boolean; feed_id: number; inserted?: number; updated?: number; error?: string }>(
      `/api/feeds/${feedId}/refresh`,
    ),
  importOpml: (file: File) => http.upload<OpmlImportResult>('/api/opml/import', file),
  exportOpmlUrl: () => '/api/opml/export',

  changes: () => http.get<Changes>('/api/changes'),
  recomputeCounts: () => http.post<{ fixed: number }>('/api/counts/recompute'),

  rules: () => http.get<RuleList>('/api/rules'),
  createRule: (payload: RulePayload) =>
    http.post<{ rule: Rule; applied: number }>('/api/rules', payload),
  updateRule: (id: number, changes: Partial<Omit<RulePayload, 'apply_to_existing'>>) =>
    http.patch<Rule>(`/api/rules/${id}`, changes),
  deleteRule: (id: number) => http.delete<{ ok: boolean }>(`/api/rules/${id}`),
  reorderRules: (ruleIds: number[]) =>
    http.post<{ ok: boolean }>('/api/rules/reorder', { rule_ids: ruleIds }),
  applyRule: (id: number) => http.post<{ applied: number }>(`/api/rules/${id}/apply`),
  applyAllRules: () => http.post<{ applied: number }>('/api/rules/apply-all'),

  aiStatus: () => http.get<AiStatus>('/api/ai/status'),
  aiSkills: (context = '') =>
    http.get<AiSkillsResponse>(
      `/api/ai/skills${context ? `?context=${encodeURIComponent(context)}` : ''}`,
    ),
  aiSwitchModels: (refresh = false) =>
    http.get<AiModelsSwitchResponse>(`/api/ai/models${refresh ? '?refresh=true' : ''}`),
  summarize: (id: number, detailed = false, refresh = false) =>
    http.post<AiTextResult>(`/api/ai/articles/${id}/summary`, { detailed, refresh }),
  translate: (id: number, targetLanguage = '') =>
    http.post<AiTextResult>(`/api/ai/articles/${id}/translate`, { target_language: targetLanguage }),
  askArticle: (
    id: number,
    question: string,
    history: { role: string; content: string }[],
    options: { skill?: string; model?: string } = {},
  ) =>
    http.post<AiAnswer>(`/api/ai/articles/${id}/ask`, {
      question,
      history,
      ...options,
    }),

  batch: (payload: {
    article_ids?: number[]
    scope?: string
    feed_id?: number
    category?: string
    filter?: string
    limit?: number
  }) => http.post<Job>('/api/ai/batch', payload),
  jobs: () => http.get<Job[]>('/api/ai/jobs'),
  job: (id: number) => http.get<Job>(`/api/ai/jobs/${id}`),

  readingStats: (params: { period?: string; offset?: number; tz_minutes?: number } = {}) => {
    const query = new URLSearchParams()
    if (params.period) query.set('period', params.period)
    if (params.offset !== undefined) query.set('offset', String(params.offset))
    query.set('tz_minutes', String(params.tz_minutes ?? -new Date().getTimezoneOffset()))
    return http.get<ReadingStats>(`/api/reading/stats?${query.toString()}`)
  },
  readingReport: (payload: {
    period?: string
    offset?: number
    tz_minutes?: number
    article_ids?: number[]
  }) =>
    http.post<Job>('/api/reading/report', {
      ...payload,
      tz_minutes: payload.tz_minutes ?? -new Date().getTimezoneOffset(),
    }),

  usage: () => http.get<UsageReport>('/api/admin/ai/usage'),

  // ---------- 应用内通知 ----------

  notifications: (params: { limit?: number; cursor?: number; unread_only?: boolean } = {}) => {
    const query = new URLSearchParams()
    if (params.limit !== undefined) query.set('limit', String(params.limit))
    if (params.cursor !== undefined) query.set('cursor', String(params.cursor))
    if (params.unread_only) query.set('unread_only', 'true')
    const suffix = query.toString()
    return http.get<NotificationList>(`/api/notifications${suffix ? `?${suffix}` : ''}`)
  },

  notificationUnread: () => http.get<{ unread: number }>('/api/notifications/unread'),

  markNotificationsRead: (ids?: number[]) =>
    http.post<{ updated: number; unread: number }>(
      '/api/notifications/read',
      ids === undefined ? {} : { ids },
    ),

  clearNotifications: () => http.delete<{ deleted: number }>('/api/notifications'),

  aiAdminConfig: () => http.get<AiAdminConfig>('/api/admin/ai/config'),
  updateAiAdminConfig: (payload: AiAdminConfigUpdate) =>
    http.put<AiAdminConfig>('/api/admin/ai/config', payload),
  testAiAdminConfig: (payload: AiTestRequest = {}) =>
    http.post<AiTestResponse>('/api/admin/ai/test', payload),
  aiModels: (payload: AiModelsRequest = {}) =>
    http.post<AiModelsResponse>('/api/admin/ai/models', payload),
  clearAiCache: (feature = '') =>
    http.delete<void>(`/api/admin/ai/cache${feature ? `?feature=${encodeURIComponent(feature)}` : ''}`),
  reindexEmbeddings: (batch = 200) =>
    http.post<ReindexResponse>(`/api/admin/ai/reindex?batch=${batch}`, {}),
  adminUsers: () => http.get<User[]>('/api/admin/users'),
  adminSettings: () => http.get<AdminSettings>('/api/admin/settings'),
  setRegistration: (open: boolean) =>
    http.put<void>('/api/admin/settings/registration', { open }),
  storageCleanup: () => http.get<CleanupStats>('/api/storage/cleanup'),
  setStorageCleanup: (payload: Partial<CleanupConfig>) =>
    http.put<CleanupConfig>('/api/storage/cleanup', payload),
  previewCleanup: () => http.post<CleanupReport>('/api/storage/cleanup/preview'),
  runCleanup: () => http.post<CleanupReport>('/api/storage/cleanup/run'),
  mediaConfig: () => http.get<MediaConfig>('/api/media/config'),
  mediaStats: () => http.get<MediaStats>('/api/media/stats'),
  setMediaConfig: (payload: Partial<MediaConfig>) =>
    http.put<MediaConfig>('/api/media/config', payload),
  pruneMedia: () => http.post<{ freed_bytes: number }>('/api/media/prune'),
  settings: () => http.get<SettingsSnapshot>('/api/settings'),
  updateSettings: (values: Record<string, unknown>) =>
    http.put<{ updated: Record<string, unknown> }>('/api/settings', { values }),
  events: () => http.get<EventsResult>('/api/search/events'),

  kbDocuments: () => http.get<KbDocumentList>('/api/kb/documents'),
  kbUpload: (file: File) => http.upload<{ document: KbDocument; chunks: number; embedded: number; embed_reason: string }>(
    '/api/kb/documents',
    file,
  ),
  kbAddArticle: (articleId: number) => http.post<KbDocument>('/api/kb/documents/from-article', { article_id: articleId }),
  kbDelete: (id: number) => http.delete<{ deleted: boolean }>(`/api/kb/documents/${id}`),
  kbChunks: (id: number) => http.get<KbChunk[]>(`/api/kb/documents/${id}/chunks`),
  kbSearch: (q: string) => http.get<KbSearchResult>(`/api/kb/search?q=${encodeURIComponent(q)}`),
  kbAsk: (
    question: string,
    history: { role: string; content: string }[] = [],
    options: { skill?: string; model?: string } = {},
  ) => http.post<KbAnswer>('/api/kb/ask', { question, history, ...options }),
}

/**
 * 读 SSE 流。返回一个可以 `stop()` 的句柄，卸载时务必调用，
 * 否则用户离开页面后连接会一直挂着。
 */
export function streamPost(
  path: string,
  payload: unknown,
  handlers: {
    onChunk: (text: string) => void
    onError: (message: string) => void
    onDone: () => void
    onMeta?: (meta: { model?: string; skill?: string }) => void
    onCitations?: (items: StreamCitation[]) => void
  },
): { stop: () => void } {
  const controller = new AbortController()

  void (async () => {
    try {
      const response = await fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        signal: controller.signal,
      })
      if (!response.ok || !response.body) {
        let message = `请求失败（${response.status}）`
        try {
          const body = (await response.json()) as { detail?: string }
          if (body.detail) message = body.detail
        } catch {
          // 保留默认文案
        }
        handlers.onError(message)
        return
      }

      const reader = response.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        // SSE 以空行分隔事件；末尾半条留到下一轮
        const parts = buffer.split('\n\n')
        buffer = parts.pop() ?? ''
        for (const part of parts) {
          if (handleEvent(part, handlers)) {
            // error 帧：服务端出错后还会正常结束连接，继续读会再触发一次
            // onDone，把刚写好的错误文案盖掉。done 帧：再读一次也是重复收尾。
            void reader.cancel().catch(() => {})
            return
          }
        }
      }
      handlers.onDone()
    } catch (error) {
      if ((error as Error).name === 'AbortError') return
      handlers.onError('连接中断，请重试')
    }
  })()

  return { stop: () => controller.abort() }
}

function handleEvent(
  block: string,
  handlers: {
    onChunk: (text: string) => void
    onError: (message: string) => void
    onDone: () => void
    onMeta?: (meta: { model?: string; skill?: string }) => void
    onCitations?: (items: StreamCitation[]) => void
  },
): boolean {
  let name = 'message'
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (line.startsWith(':')) continue // 心跳注释
    if (line.startsWith('event:')) name = line.slice(6).trim()
    else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
  }
  const text = data.join('\n')
  if (!text) return false

  if (name === 'meta') {
    try {
      const parsed = JSON.parse(text) as { model?: string; skill?: string }
      handlers.onMeta?.(parsed)
    } catch {
      // 忽略元信息解析异常
    }
    return false
  }
  if (name === 'error') {
    try {
      handlers.onError(String((JSON.parse(text) as { error?: string }).error ?? '生成失败'))
    } catch {
      handlers.onError('生成失败')
    }
    return true
  }
  if (name === 'citations') {
    try {
      const parsed = JSON.parse(text) as { citations?: StreamCitation[] }
      if (parsed.citations) handlers.onCitations?.(parsed.citations)
    } catch {
      // 引用只是锦上添花，解析失败不影响已生成的回答
    }
    return false
  }
  if (name === 'done') {
    // done 帧已经代表收尾，读完就停：继续读到 EOF 会再触发一次 onDone，
    // 调用方会把同一段结果处理两遍。
    handlers.onDone()
    return true
  }
  handlers.onChunk(text)
  return false
}
