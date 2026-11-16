"""迁移脚本。每个版本一段 SQL，只追加不修改。

约定：
- 时间统一存 TEXT（UTC、微秒、Z 后缀），字符串排序即时间排序。
- 布尔统一存 INTEGER 0/1。
- 迁移必须是纯 SQL，由执行器包在 BEGIN IMMEDIATE / COMMIT 里整段提交。
  不用 Python 回调，因为 sqlite3 的 executescript 会先提交挂起事务，
  一旦掺进回调就没法保证「整段迁移要么全成要么全退」。
"""

from __future__ import annotations

V1_INITIAL = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    email           TEXT    NOT NULL,
    email_lower     TEXT    NOT NULL UNIQUE,
    display_name    TEXT    NOT NULL DEFAULT '',
    password_hash   TEXT    NOT NULL,
    role            TEXT    NOT NULL CHECK (role IN ('admin', 'member')),
    change_seq      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash   TEXT    NOT NULL UNIQUE,
    created_at   TEXT    NOT NULL,
    expires_at   TEXT    NOT NULL,
    last_seen_at TEXT    NOT NULL,
    revoked_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

CREATE TABLE IF NOT EXISTS feeds (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    url_normalized   TEXT    NOT NULL UNIQUE,
    url              TEXT    NOT NULL,
    title            TEXT    NOT NULL DEFAULT '',
    link             TEXT,
    image_url        TEXT,
    description      TEXT,
    source_type      TEXT    NOT NULL DEFAULT 'rss'
                     CHECK (source_type IN ('rss', 'xpath', 'script')),
    source_config    TEXT    NOT NULL DEFAULT '{}',
    visibility       TEXT    NOT NULL DEFAULT 'public'
                     CHECK (visibility IN ('public', 'private')),
    owner_id         INTEGER REFERENCES users(id) ON DELETE CASCADE,
    last_fetched_at  TEXT,
    last_success_at  TEXT,
    last_error       TEXT,
    failure_count    INTEGER NOT NULL DEFAULT 0,
    next_refresh_at  TEXT,
    refresh_override INTEGER,
    created_at       TEXT    NOT NULL,
    CHECK (
        (visibility = 'public' AND owner_id IS NULL)
        OR (visibility = 'private' AND owner_id IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_feeds_next_refresh ON feeds(next_refresh_at);
CREATE INDEX IF NOT EXISTS idx_feeds_owner ON feeds(owner_id, visibility);

CREATE TABLE IF NOT EXISTS articles (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id         INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
    unique_id       TEXT    NOT NULL UNIQUE,
    title           TEXT    NOT NULL DEFAULT '',
    url             TEXT,
    author          TEXT,
    published_at    TEXT    NOT NULL,
    published_exact INTEGER NOT NULL DEFAULT 1,
    image_url       TEXT,
    audio_url       TEXT,
    video_url       TEXT,
    summary         TEXT,
    content_hash    TEXT,
    fetched_at      TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_articles_feed_published
    ON articles(feed_id, published_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_articles_published
    ON articles(published_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS article_contents (
    article_id INTEGER PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE,
    html       TEXT,
    text       TEXT,
    source     TEXT NOT NULL DEFAULT 'feed',
    fetched_at TEXT NOT NULL,
    error      TEXT
);

CREATE TABLE IF NOT EXISTS subscriptions (
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    feed_id      INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
    category     TEXT    NOT NULL DEFAULT '',
    position     INTEGER NOT NULL DEFAULT 0,
    custom_title TEXT,
    unread_count INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT    NOT NULL,
    PRIMARY KEY (user_id, feed_id)
);
CREATE INDEX IF NOT EXISTS idx_subscriptions_user ON subscriptions(user_id);
CREATE INDEX IF NOT EXISTS idx_subscriptions_feed ON subscriptions(feed_id);

CREATE TABLE IF NOT EXISTS user_article_state (
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    article_id    INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    is_read       INTEGER NOT NULL DEFAULT 0,
    is_favorite   INTEGER NOT NULL DEFAULT 0,
    is_read_later INTEGER NOT NULL DEFAULT 0,
    is_hidden     INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT    NOT NULL,
    PRIMARY KEY (user_id, article_id)
);
CREATE INDEX IF NOT EXISTS idx_state_user_read
    ON user_article_state(user_id, is_read);
CREATE INDEX IF NOT EXISTS idx_state_user_favorite
    ON user_article_state(user_id, is_favorite);
CREATE INDEX IF NOT EXISTS idx_state_user_readlater
    ON user_article_state(user_id, is_read_later);
CREATE INDEX IF NOT EXISTS idx_state_article
    ON user_article_state(article_id);

CREATE TABLE IF NOT EXISTS article_tags (
    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    tag        TEXT    NOT NULL,
    source     TEXT    NOT NULL DEFAULT 'ai'
               CHECK (source IN ('ai', 'manual')),
    created_at TEXT    NOT NULL,
    PRIMARY KEY (article_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_tags_tag ON article_tags(tag);

CREATE TABLE IF NOT EXISTS entities (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    name_lower  TEXT    NOT NULL,
    kind        TEXT    NOT NULL DEFAULT 'unknown',
    merged_into INTEGER REFERENCES entities(id) ON DELETE SET NULL,
    ignored     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL,
    UNIQUE (name_lower, kind)
);

CREATE TABLE IF NOT EXISTS article_entities (
    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    entity_id  INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    created_at TEXT    NOT NULL,
    PRIMARY KEY (article_id, entity_id)
);
CREATE INDEX IF NOT EXISTS idx_article_entities_entity
    ON article_entities(entity_id, article_id);

CREATE TABLE IF NOT EXISTS ai_cache (
    cache_key  TEXT PRIMARY KEY,
    feature    TEXT NOT NULL,
    payload    TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_ai_cache_feature ON ai_cache(feature);

CREATE TABLE IF NOT EXISTS ai_usage (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    feature       TEXT    NOT NULL,
    model         TEXT    NOT NULL,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_micros   INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_usage_created ON ai_usage(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ai_usage_feature ON ai_usage(feature, created_at);

CREATE TABLE IF NOT EXISTS ai_jobs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT    NOT NULL,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status     TEXT    NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending','running','done','failed','cancelled')),
    progress   INTEGER NOT NULL DEFAULT 0,
    total      INTEGER NOT NULL DEFAULT 0,
    payload    TEXT    NOT NULL DEFAULT '{}',
    result     TEXT,
    error      TEXT,
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_jobs_user ON ai_jobs(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS documents (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       TEXT    NOT NULL,
    source_type TEXT    NOT NULL
                CHECK (source_type IN ('upload','note','article')),
    origin      TEXT,
    reason      TEXT    NOT NULL CHECK (reason IN ('favorite','explicit')),
    article_id  INTEGER REFERENCES articles(id) ON DELETE CASCADE,
    byte_size   INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL,
    CHECK (
        (source_type = 'article' AND article_id IS NOT NULL)
        OR (source_type <> 'article' AND article_id IS NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_documents_user ON documents(user_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_user_article
    ON documents(user_id, article_id) WHERE article_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS document_chunks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id     INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    seq             INTEGER NOT NULL,
    text            TEXT    NOT NULL,
    token_count     INTEGER NOT NULL DEFAULT 0,
    embedding       BLOB,
    embedding_model TEXT,
    UNIQUE (document_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_chunks_document ON document_chunks(document_id, seq);

CREATE TABLE IF NOT EXISTS article_vectors (
    article_id      INTEGER PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE,
    embedding       BLOB    NOT NULL,
    dim             INTEGER NOT NULL,
    embedding_model TEXT    NOT NULL,
    created_at      TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_article_vectors_model
    ON article_vectors(embedding_model);

CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

# v2：公共源下架。listed=0 表示不在公共目录中出现，但源与文章、已有订阅
# 全部保留（spec public-catalog「公共源下架」）。私有源恒为 0，不参与目录。
V2_FEED_LISTED = """
ALTER TABLE feeds ADD COLUMN listed INTEGER NOT NULL DEFAULT 1;
CREATE INDEX IF NOT EXISTS idx_feeds_catalog ON feeds(visibility, listed);
"""

# v3：自动翻译的标题。为空表示还没翻过；与原文相同表示"本来就是目标语言"，
# 这样不必每次巡检都重新调用模型。
V3_ARTICLE_TITLE_TRANSLATED = """
ALTER TABLE articles ADD COLUMN title_translated TEXT;
"""

# v4：抽取时间。之前靠"没有 ai 标签且没有实体"判断是否抽过，两个问题：
# 抽取结果为空（模型认为没什么可抽）的文章永远算"没抽过"→ 每轮重试烧钱；
# 用户手工删掉唯一标签后，下一轮又会被加回来。
# 用时间戳显式记录"抽过了"，删标签只是删标签，不触发重抽。
V4_ARTICLE_ENRICHED_AT = """
ALTER TABLE articles ADD COLUMN enriched_at TEXT;
"""

# v5：把 RSS 摘要从"正文"里拆出来。
# 老代码没拿到 content:encoded 就把 description 当正文写进 article_contents
# 且 source='feed'，补抓逻辑看到"已有正文"就短路，于是摘要永远留在库里。
# 现在 source='excerpt' 表示"这只是摘要，值得去原网页补抓"。
# 用 html 长度分档：实测库里 85 条摘要在 500 字节以下，正文都在 2500 字节
# 以上，中间空档很大，按 600 切不会误伤。
V5_ARTICLE_CONTENT_EXCERPT = """
UPDATE article_contents
   SET source = 'excerpt'
 WHERE source = 'feed'
   AND html IS NOT NULL
   AND length(html) < 600;
"""

# v6：过滤规则。条件与动作都存 JSON 文本，不在 SQL 里展开成列。
# 理由：条件是一棵可嵌套的布尔表达式，动作是有序列表，都随产品演进而变形；
# 拆成关系表要面对"规则有几种条件类型"这种伪问题，而规则总量是每人几十条，
# 读写一次全表也不到 1KB。SQL 只需要能按 user_id + enabled 取出候选。
V6_RULES = """
CREATE TABLE rules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT    NOT NULL,
    enabled     INTEGER NOT NULL DEFAULT 1,
    position    INTEGER NOT NULL DEFAULT 0,
    conditions  TEXT    NOT NULL DEFAULT '[]',
    actions     TEXT    NOT NULL DEFAULT '[]',
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);
CREATE INDEX idx_rules_user ON rules(user_id, position, id);
"""

# v7：阅读事件。统计与阅读报告要回答"这段时间读了什么"，而
# user_article_state.updated_at 只是最后一次状态变更时间——点完已读再点收藏，
# 阅读时间就被收藏时间覆盖了，按它统计会把一批"顺手中意"的文章算到错误的日子里。
# 所以单独记一条只追加不改写的事件行。
# 只记用户主动读的（点开标记、全部已读）；规则自动标记的不记，理由见
# airss/reader/state.py 里 _record_reads_sync 的注释。
V7_READING_EVENTS = """
CREATE TABLE reading_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    article_id  INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    occurred_at TEXT    NOT NULL
);
CREATE INDEX idx_reading_events_user_time ON reading_events(user_id, occurred_at);
CREATE INDEX idx_reading_events_article ON reading_events(article_id);
"""

# v8：条件请求。HTTP 缓存头原本只在 FetchResult 里返回，没有任何地方保存，
# 于是每次刷新都把整份 feed 重新拉一遍——明明 fetch() 里已经写好了
# If-None-Match / If-Modified-Since 与 304 短路，却从来没被触发过。
# 两列都允许为空：服务端不提供校验器时保持 NULL，下次照常全量抓。
V8_FEED_HTTP_CACHE = """
ALTER TABLE feeds ADD COLUMN etag TEXT;
ALTER TABLE feeds ADD COLUMN last_modified TEXT;
"""

# v9：每个订阅源自己的打开方式。
#
# 放在 subscriptions 而不是 feeds：阅读偏好属于「我怎么看这个源」，
# 不是源本身的属性。同一个人订同一个源、另一个人也订它，想用的呈现
# 方式可能正好相反，写在 feeds 上会互相覆盖。
#
# 三态而不是布尔：'' 表示跟随全局设置，'rendered' / 'webpage' 才是覆盖。
# 用空串而不是 NULL，是因为「未设置」在 SQL 与 Python 两侧要判两次空，
# 统一成一个明确的值更省事。
V9_SUBSCRIPTION_VIEW_MODE = """
ALTER TABLE subscriptions ADD COLUMN view_mode TEXT NOT NULL DEFAULT '';
"""

# v10：应用内通知。
#
# 日志文件只有能登服务器的人看得到。源连续抓取失败、自动清理删掉一批正文，
# 这些事用户都该知道，但不该靠他去翻 stderr。
#
# 只记「没有人主动触发、却会影响到他」的事件。用户自己点的操作有即时反馈，
# 塞进通知栏只会把真正重要的消息淹掉。
V10_ACTIVITY_LOG = """
CREATE TABLE activity_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind       TEXT    NOT NULL,
    level      TEXT    NOT NULL DEFAULT 'info'
               CHECK (level IN ('info', 'warning', 'error')),
    title      TEXT    NOT NULL,
    detail     TEXT    NOT NULL DEFAULT '',
    link       TEXT,
    created_at TEXT    NOT NULL,
    read_at    TEXT
);
CREATE INDEX idx_activity_user_time ON activity_log(user_id, created_at DESC, id DESC);
CREATE INDEX idx_activity_user_unread ON activity_log(user_id) WHERE read_at IS NULL;
"""

# v11：把 user_article_state 的三个全量复合索引换成两个部分索引。
#
# 原来那三个 (user_id, is_read) / (user_id, is_favorite) / (user_id, is_read_later)
# 一次都没被用过：执行计划里所有查询都走主键 (user_id, article_id)。原因是
# 筛选条件写在 LEFT JOIN 之后的 COALESCE 上，SQLite 没法把它下推成索引查找，
# 只能先扫文章再逐篇回表。
#
# 实测（10 万篇文章 / 3 万条状态 / 120 条收藏）：
#   - 收藏列表  37.20ms → 0.07ms
#   - 索引体积  1624KB  → 720KB
# 前提是查询侧同时把 LEFT JOIN 改成 JOIN，见 airss/reader/articles.py 的
# _uses_inner_state()。
#
# is_read 不建索引：未读是稠密条件（状态行里绝大多数都是未读），部分索引
# WHERE is_read = 0 反而比主键回表更慢；而 mark_all_read 与 recompute_unread
# 都是按 (user_id, article_id) 点查，主键已经够用。
#
# 新建库会在 v1 里先建出那三个索引再由这里删掉，多绕一步。这是「迁移只追加」
# 的代价，比让 V1_INITIAL 与 v11 之后的结构不一致更划算。
V11_STATE_PARTIAL_INDEXES = """
DROP INDEX IF EXISTS idx_state_user_read;
DROP INDEX IF EXISTS idx_state_user_favorite;
DROP INDEX IF EXISTS idx_state_user_readlater;
CREATE INDEX idx_state_user_favorite
    ON user_article_state(user_id, article_id) WHERE is_favorite = 1;
CREATE INDEX idx_state_user_readlater
    ON user_article_state(user_id, article_id) WHERE is_read_later = 1;
"""

# 版本号 → (说明, SQL)。只追加，不修改已发布的条目。
MIGRATIONS: list[tuple[int, str, str]] = [
    (1, "初始 schema", V1_INITIAL),
    (2, "公共源下架标记", V2_FEED_LISTED),
    (3, "标题译文", V3_ARTICLE_TITLE_TRANSLATED),
    (4, "抽取时间", V4_ARTICLE_ENRICHED_AT),
    (5, "摘要与正文分离", V5_ARTICLE_CONTENT_EXCERPT),
    (6, "过滤规则", V6_RULES),
    (7, "阅读事件", V7_READING_EVENTS),
    (8, "条件请求校验器", V8_FEED_HTTP_CACHE),
    (9, "订阅源打开方式", V9_SUBSCRIPTION_VIEW_MODE),
    (10, "应用内通知", V10_ACTIVITY_LOG),
    (11, "状态表部分索引", V11_STATE_PARTIAL_INDEXES),
]
