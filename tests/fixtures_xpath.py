BLOG_HTML = """<!DOCTYPE html>
<html><head><title>博客</title></head>
<body>
  <main>
    <article class="post">
      <h2><a href="/posts/1">第一篇文章</a></h2>
      <time datetime="2026-01-05T09:00:00Z">2026-01-05</time>
      <p class="excerpt">摘要一</p>
    </article>
    <article class="post">
      <h2><a href="https://blog.example.com/posts/2">第二篇文章</a></h2>
      <time datetime="2026-01-04 20:15">2026-01-04</time>
      <p class="excerpt">摘要二</p>
    </article>
    <div class="ad">广告位，不含标题链接</div>
  </main>
</body></html>
"""

SIMPLE_HTML = """<html><body>
  <ul>
    <li><a href="/a">A</a></li>
    <li><a href="/b">B</a></li>
  </ul>
</body></html>
"""


CONFIG = {
    "item": "article.post",
    "title": "h2 a",
    "link": "h2 a@href",
    "date": "time@datetime",
    "summary": "p.excerpt",
}
