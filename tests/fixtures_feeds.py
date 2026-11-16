RSS_2 = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Example Feed</title>
    <link>https://example.com</link>
    <description>示例源</description>
    <item>
      <title>第一篇</title>
      <link>https://example.com/posts/1</link>
      <guid isPermaLink="false">post-1</guid>
      <pubDate>Mon, 02 Jan 2026 10:00:00 GMT</pubDate>
      <author>alice@example.com (Alice)</author>
      <description>&lt;p&gt;这是&lt;b&gt;摘要&lt;/b&gt;内容&lt;/p&gt;</description>
      <enclosure url="https://example.com/a.mp3" type="audio/mpeg" length="1234"/>
    </item>
    <item>
      <title>第二篇</title>
      <link>https://example.com/posts/2</link>
      <description>没有发布时间，也没有 guid</description>
    </item>
  </channel>
</rss>
"""

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom 示例</title>
  <link href="https://atom.example.com/"/>
  <subtitle>带内容的 atom</subtitle>
  <entry>
    <title>Atom 文章</title>
    <link href="https://atom.example.com/1"/>
    <id>tag:atom.example.com,2026:1</id>
    <updated>2026-01-03T08:30:00Z</updated>
    <author><name>Bob</name></author>
    <content type="html">&lt;p&gt;正文&lt;/p&gt;&lt;img src="https://atom.example.com/cover.png"/&gt;</content>
  </entry>
</feed>
"""

HTML_PAGE = """<!DOCTYPE html>
<html><head><title>Just a page</title></head>
<body><h1>Not a feed</h1></body></html>
"""

BROKEN_XML = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Broken & Feed</title>
<item><title>未转义的 & 符号</title><link>https://example.com/x</link></item>
</channel></rss>
"""
