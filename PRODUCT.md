# PRODUCT.md

Durable product truth for AIRSS. Visual decisions live in `design.md`; this file owns only facts about what the product is and does.

## Identity

- **Name:** AIRSS (AIRSS Reader)
- **Category:** Self-hosted RSS / feed reader with an integrated AI reading assistant.
- **Tagline (working):** 一个把阅读还给内容的阅读器。
- **Primary language:** Simplified Chinese (`zh-CN`) UI. Article content is whatever the subscribed feeds carry — overwhelmingly Chinese, frequently mixed CJK/Latin, occasionally long-form.

## Platform

- **Platform:** `web` — responsive, single-page application.
- **Desktop:** three-column workspace (navigation / article list / reading pane) plus an optional fourth "AI assistant" column. Column widths are user-resizable and persisted.
- **Mobile (<1024px):** single-column with a navigation drawer, list/reader switch, and a full-screen assistant layer.
- **Installable:** PWA (manifest + service worker). Offline reads already-cached article content; a banner states the degraded state.
- **Themes:** light / dark / follow-system. Accent colour, glass intensity, motion, density, and reader typography are user-adjustable and persisted. Colour is a user preference, not a fixed brand commitment.

## Users & roles

- **Anonymous:** login / registration only. First run may enter a "setup" flow that creates the initial admin.
- **Member:** subscribe, read, organise, search, and use AI features on their own data.
- **Admin:** everything a member can do, plus user management, AI provider configuration, public-feed catalog listing/delisting, usage reports, and global counts recomputation.

## Core workflows

1. **Collect:** subscribe by URL or from a public catalog; import/export OPML; organise feeds into categories; refresh a feed on demand; hide/delist sources.
2. **Triage:** unread / all / favorites / read-later filters; per-feed and per-category unread counts; mark read (auto or manual), favorite, read later, hide, mark-all-read; 5s change polling with sequence-based invalidation; virtualised list.
3. **Read:** extracted article HTML with a typography-controlled reading measure, images with lightbox, external links, offline fallback, and "visit original".
4. **Think with AI:** per-article summary (streaming) and translation, browser text-to-speech with rate cycling, "ask this article", knowledge-base question answering with citations that scroll + flash the source passage, batch analysis jobs, and a multi-context assistant panel (article / knowledge base / batch).
5. **Knowledge base:** upload documents, add an article, search, ask, delete.
6. **Administrate:** users, AI provider settings, public catalog visibility, usage/events reports.

## Constraints & commitments

- **Self-hosted, offline-capable:** no runtime CDN dependency; fonts must not require network fetch.
- **Backend contract is stable:** the frontend consumes the existing `/api/*` REST + SSE endpoints. A visual redesign must not change API shapes.
- **Framework:** Vue 3 + Vite + TypeScript + Tailwind CSS 4 + Pinia + vue-router, with `ant-design-vue` for form/table/menu primitives. Backend is Python (FastAPI) over SQLite.
- **Accessibility:** dark mode, reduced-motion preference, keyboard focus visibility, and sufficient text contrast are expected. Chinese text needs a deliberate type scale and measure — Latin-only typography assumptions do not transfer.

## What this product is not

- Not a social/feed-sharing product; no public timeline or recommendations.
- Not a dashboard of metrics. Data visualisation appears only inside the admin usage report.
- Not a marketing site; there is no landing/hero surface to sell the product.
