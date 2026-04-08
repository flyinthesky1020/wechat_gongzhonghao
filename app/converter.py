import html
import mimetypes
import os
import re
from base64 import b64encode
from datetime import datetime

import markdownify
from bs4 import BeautifulSoup


def convert_html_to_markdown(html_content: str) -> str:
    """Convert HTML content to Markdown using markdownify."""
    md = markdownify.markdownify(
        html_content,
        heading_style="ATX",
        bullets="-",
        strip=["script", "style", "iframe"],
        newline_style="backslash",
    )
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip()


def sanitize_filename(date_str: str, title: str, extension: str = ".md", max_length: int = 80) -> str:
    """Create a safe filename from date and title."""
    safe_title = re.sub(r'[/\\:*?"<>|]', "", title)
    safe_title = re.sub(r"[\s]+", "-", safe_title).strip("-")

    prefix = f"{date_str}-" if date_str else ""
    max_title_len = max_length - len(prefix)
    if len(safe_title) > max_title_len:
        safe_title = safe_title[:max_title_len].rstrip("-")

    return f"{prefix}{safe_title}{extension}"


def format_number(value) -> str:
    """Format a number value, handling WeChat strings like '10万+'."""
    if value is None:
        return "0"
    if isinstance(value, int):
        return str(value)
    s = str(value).strip()
    if not s or s == "0":
        return "0"
    return s


def format_comments_section(comments: list) -> str:
    """Format comments as Markdown."""
    if not comments:
        return ""

    lines = ["\n---\n## 评论区\n"]

    for comment in comments:
        nickname = comment.get("nickname", "匿名用户")
        create_time = comment.get("create_time", 0)
        content = comment.get("content", "")
        like_num = comment.get("like_num", 0)

        try:
            date_str = datetime.fromtimestamp(int(create_time)).strftime("%Y-%m-%d") if create_time else ""
        except (ValueError, OSError):
            date_str = ""

        lines.append(f"\n**{nickname}** · {date_str}")
        lines.append(f"> {content}")

        if like_num:
            lines.append(f"\n  👍 {like_num}")

        for reply in comment.get("reply_list", []):
            r_nick = reply.get("nickname", "匿名用户")
            r_time = reply.get("create_time", 0)
            r_content = reply.get("content", "")
            try:
                r_date = datetime.fromtimestamp(int(r_time)).strftime("%Y-%m-%d") if r_time else ""
            except (ValueError, OSError):
                r_date = ""

            lines.append(f"\n  **{r_nick}** · {r_date}")
            lines.append(f"  > {r_content}")

        lines.append("")

    return "\n".join(lines)


def article_to_markdown(article_data: dict, comments: list = None) -> str:
    """Convert scraped article data to a complete Markdown document."""
    title = article_data.get("title", "无标题")
    author = article_data.get("author", "")
    date = article_data.get("date", "")
    url = article_data.get("url", "")
    reads = format_number(article_data.get("reads", 0))
    likes = format_number(article_data.get("likes", 0))
    shares = format_number(article_data.get("shares", 0))
    comments_count = format_number(article_data.get("comments_count", 0))

    safe_title = title.replace('"', '\\"')
    safe_author = author.replace('"', '\\"')
    safe_url = url.replace('"', '\\"')

    frontmatter = f"""---
title: "{safe_title}"
author: "{safe_author}"
date: "{date}"
url: "{safe_url}"
reads: {reads}
likes: {likes}
shares: {shares}
comments_count: {comments_count}
---"""

    content_html = article_data.get("content_html", "")
    content_md = convert_html_to_markdown(content_html) if content_html else "_内容为空_"
    comments_md = format_comments_section(comments or [])

    parts = [frontmatter, f"\n# {title}\n", content_md]
    if comments_md:
        parts.append(comments_md)
    return "\n".join(parts)


def _comment_to_html(comment: dict) -> str:
    nickname = html.escape(comment.get("nickname", "匿名用户"))
    content = html.escape(comment.get("content", ""))
    like_num = comment.get("like_num", 0)
    create_time = comment.get("create_time", 0)
    try:
        date_str = datetime.fromtimestamp(int(create_time)).strftime("%Y-%m-%d") if create_time else ""
    except (ValueError, OSError):
        date_str = ""

    replies_html = []
    for reply in comment.get("reply_list", []):
        r_nick = html.escape(reply.get("nickname", "匿名用户"))
        r_content = html.escape(reply.get("content", ""))
        r_time = reply.get("create_time", 0)
        try:
            r_date = datetime.fromtimestamp(int(r_time)).strftime("%Y-%m-%d") if r_time else ""
        except (ValueError, OSError):
            r_date = ""
        replies_html.append(
            f"""
            <div class="comment-reply">
              <div class="comment-meta">{r_nick} · {r_date}</div>
              <div class="comment-content">{r_content}</div>
            </div>
            """
        )

    like_html = f'<div class="comment-like">点赞 {like_num}</div>' if like_num else ""
    return f"""
    <div class="comment-item">
      <div class="comment-meta">{nickname} · {date_str}</div>
      <div class="comment-content">{content}</div>
      {like_html}
      {"".join(replies_html)}
    </div>
    """


def _style_without_hidden_flags(style_value: str) -> str:
    if not style_value:
        return ""

    kept = []
    for chunk in style_value.split(";"):
        rule = chunk.strip()
        if not rule or ":" not in rule:
            continue
        prop, value = [part.strip() for part in rule.split(":", 1)]
        prop_lower = prop.lower()
        value_lower = value.lower().replace(" ", "")
        if prop_lower == "display" and value_lower == "none":
            continue
        if prop_lower == "visibility" and value_lower == "hidden":
            continue
        if prop_lower == "opacity" and value_lower in {"0", "0.0", "0%"}:
            continue
        kept.append(f"{prop}: {value}")
    return "; ".join(kept)


def _path_to_file_url(path: str) -> str:
    return "file://" + os.path.abspath(path)


def _image_path_to_data_uri(path: str) -> str:
    mime_type, _ = mimetypes.guess_type(path)
    mime_type = mime_type or "application/octet-stream"
    with open(path, "rb") as f:
        encoded = b64encode(f.read()).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def _pick_best_image_src(tag) -> str:
    candidates = [tag.get("data-src"), tag.get("src")]
    for candidate in candidates:
        if not candidate:
            continue
        lower = candidate.lower()
        if lower.startswith("data:image/gif"):
            continue
        return candidate
    return tag.get("data-src") or tag.get("src") or ""


def _normalize_pdf_content_html(content_html: str, output_dir: str) -> str:
    """Normalize article HTML for static browser printing."""
    soup = BeautifulSoup(content_html or "<p>内容为空</p>", "lxml")
    root = soup.find("div", id="js_content") or soup.find("div", class_="rich_media_content") or soup

    root.attrs.pop("class", None)
    root.attrs.pop("id", None)
    root_style = _style_without_hidden_flags(root.get("style", ""))
    if root_style:
        root["style"] = root_style
    elif root.has_attr("style"):
        del root["style"]
    if root.has_attr("hidden"):
        del root["hidden"]

    for tag in root.find_all(["script", "style", "iframe"]):
        tag.decompose()

    for tag in root.find_all(True):
        if tag.name == "img":
            src = _pick_best_image_src(tag)
            if src and not src.startswith(("http://", "https://", "file://", "data:")):
                local_path = os.path.join(output_dir, src)
                if os.path.exists(local_path):
                    try:
                        tag["src"] = _image_path_to_data_uri(local_path)
                    except Exception:
                        tag["src"] = _path_to_file_url(local_path)
                else:
                    tag["src"] = _path_to_file_url(local_path)
            elif src.startswith("file://"):
                tag["src"] = src
            elif src:
                tag["src"] = src

            if tag.get("data-src"):
                del tag["data-src"]

            tag.attrs.pop("srcset", None)
            tag.attrs.pop("data-type", None)
            tag.attrs.pop("data-w", None)
            tag.attrs.pop("data-width", None)
            tag.attrs.pop("data-ratio", None)
            tag.attrs.pop("class", None)
            tag.attrs.pop("style", None)
            tag.attrs.pop("id", None)
            continue

        tag.attrs.pop("class", None)
        tag.attrs.pop("id", None)
        cleaned_style = _style_without_hidden_flags(tag.get("style", ""))
        if cleaned_style:
            tag["style"] = cleaned_style
        elif tag.has_attr("style"):
            del tag["style"]
        if tag.has_attr("hidden"):
            del tag["hidden"]

    for span in root.find_all("span"):
        if span.find("img"):
            continue
        span.unwrap()

    return str(root)


def article_to_pdf_html(article_data: dict, comments: list = None) -> str:
    """Build a browser-rendered HTML document for high-fidelity PDF export."""
    title = html.escape(article_data.get("title", "无标题"))
    author = html.escape(article_data.get("author", "") or "未知")
    date = html.escape(article_data.get("date", "") or "未知")
    url = html.escape(article_data.get("url", ""))
    reads = html.escape(format_number(article_data.get("reads", 0)))
    likes = html.escape(format_number(article_data.get("likes", 0)))
    shares = html.escape(format_number(article_data.get("shares", 0)))
    comments_count = html.escape(format_number(article_data.get("comments_count", 0)))
    content_html = article_data.get("content_html", "") or "<p>内容为空</p>"

    comments_html = ""
    if comments:
        comments_html = f"""
        <section class="comments">
          <h2>评论区</h2>
          {"".join(_comment_to_html(comment) for comment in comments)}
        </section>
        """

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{title}</title>
  <style>
    @page {{
      size: A4;
      margin: 14mm 12mm 16mm;
    }}
    * {{
      box-sizing: border-box;
    }}
    body {{
      margin: 0;
      background: #eef1f4;
      color: #1f1f1f;
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
      -webkit-print-color-adjust: exact;
      print-color-adjust: exact;
    }}
    .page {{
      max-width: 820px;
      margin: 0 auto;
      background: #fff;
      padding: 28px 28px 36px;
    }}
    .title {{
      font-size: 30px;
      line-height: 1.35;
      font-weight: 700;
      margin: 0 0 14px;
      word-break: break-word;
    }}
    .meta {{
      font-size: 13px;
      line-height: 1.8;
      color: #6b7280;
      margin-bottom: 18px;
    }}
    .stats {{
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      margin-bottom: 14px;
      font-size: 12px;
      color: #4b5563;
    }}
    .stat {{
      background: #f3f4f6;
      border-radius: 999px;
      padding: 4px 10px;
    }}
    .source-link {{
      margin-bottom: 20px;
      font-size: 12px;
      color: #6b7280;
      word-break: break-all;
    }}
    .source-link a {{
      color: #2563eb;
      text-decoration: none;
    }}
    .article {{
      font-size: 17px;
      line-height: 1.8;
      word-break: break-word;
    }}
    .article * {{
      max-width: 100% !important;
    }}
    .article p,
    .article section,
    .article blockquote,
    .article ul,
    .article ol,
    .article figure {{
      margin-top: 0;
      margin-bottom: 1em;
    }}
    .article img {{
      display: block;
      max-width: 100%;
      height: auto !important;
      margin: 0.9em auto;
      page-break-inside: avoid;
    }}
    .article h1,
    .article h2,
    .article h3,
    .article h4 {{
      line-height: 1.45;
      margin: 1.2em 0 0.6em;
      font-weight: 700;
    }}
    .article blockquote {{
      margin-left: 0;
      padding: 0.7em 1em;
      border-left: 4px solid #d1d5db;
      background: #f9fafb;
      color: #374151;
    }}
    .article table {{
      width: 100% !important;
      border-collapse: collapse;
      font-size: 14px;
      margin-bottom: 1em;
    }}
    .article td,
    .article th {{
      border: 1px solid #e5e7eb;
      padding: 8px 10px;
    }}
    .comments {{
      margin-top: 36px;
      border-top: 1px solid #e5e7eb;
      padding-top: 20px;
      page-break-before: auto;
    }}
    .comments h2 {{
      margin: 0 0 16px;
      font-size: 22px;
    }}
    .comment-item {{
      margin-bottom: 16px;
      padding: 14px 16px;
      background: #f9fafb;
      border-radius: 12px;
      page-break-inside: avoid;
    }}
    .comment-meta {{
      color: #6b7280;
      font-size: 12px;
      margin-bottom: 8px;
    }}
    .comment-content {{
      font-size: 14px;
      line-height: 1.75;
      white-space: pre-wrap;
    }}
    .comment-like {{
      margin-top: 8px;
      font-size: 12px;
      color: #6b7280;
    }}
    .comment-reply {{
      margin-top: 10px;
      padding-top: 10px;
      border-top: 1px dashed #d1d5db;
    }}
  </style>
</head>
<body>
  <main class="page">
    <h1 class="title">{title}</h1>
    <div class="meta">作者: {author} · 日期: {date}</div>
    <div class="stats">
      <span class="stat">阅读 {reads}</span>
      <span class="stat">在看 {likes}</span>
      <span class="stat">分享 {shares}</span>
      <span class="stat">评论 {comments_count}</span>
    </div>
    <div class="source-link">原文链接: <a href="{url}">{url}</a></div>
    <article class="article">{content_html}</article>
    {comments_html}
  </main>
</body>
</html>
"""


def save_article_as_pdf(article_data: dict, comments: list, output_dir: str) -> str:
    """Save article as a browser-rendered PDF to preserve layout and images."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("PDF 导出依赖未安装，请重新运行 setup.sh") from exc

    os.makedirs(output_dir, exist_ok=True)
    filename = sanitize_filename(article_data.get("date", ""), article_data.get("title", "无标题"), extension=".pdf")
    filepath = os.path.join(output_dir, filename)

    if os.path.exists(filepath):
        base = filepath[:-4]
        counter = 1
        while os.path.exists(f"{base}-{counter}.pdf"):
            counter += 1
        filepath = f"{base}-{counter}.pdf"

    normalized_article = dict(article_data)
    normalized_article["content_html"] = _normalize_pdf_content_html(article_data.get("content_html", ""), output_dir)
    html_doc = article_to_pdf_html(normalized_article, comments or [])

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 900, "height": 1200}, device_scale_factor=2)
            page.set_content(html_doc, wait_until="domcontentloaded")
            page.emulate_media(media="screen")
            page.evaluate(
                """
                async () => {
                  const images = Array.from(document.images || []);
                  await Promise.all(images.map(async (img) => {
                    if (!img.getAttribute('src')) return;
                    if (!img.complete || img.naturalWidth === 0) {
                      await new Promise((resolve) => {
                        const done = () => resolve();
                        img.addEventListener('load', done, { once: true });
                        img.addEventListener('error', done, { once: true });
                        setTimeout(resolve, 8000);
                      });
                    }
                    if (img.decode) {
                      try { await img.decode(); } catch (_) {}
                    }
                  }));
                }
                """
            )
            try:
                page.wait_for_function(
                    """
                    () => Array.from(document.images || []).every((img) => {
                      const src = img.getAttribute('src');
                      if (!src) return true;
                      return img.complete && img.naturalWidth > 0;
                    })
                    """,
                    timeout=15000,
                )
            except Exception:
                pass
            page.wait_for_timeout(1500)
            page.pdf(
                path=filepath,
                format="A4",
                print_background=True,
                prefer_css_page_size=True,
            )
            browser.close()
    finally:
        pass

    return filepath


def save_article(article_data: dict, comments: list, output_dir: str, output_format: str = "md") -> str:
    """Save article as Markdown or PDF file. Returns the file path."""
    os.makedirs(output_dir, exist_ok=True)

    if output_format == "pdf":
        return save_article_as_pdf(article_data, comments, output_dir)
    if output_format != "md":
        raise ValueError("不支持的导出格式")

    filename = sanitize_filename(article_data.get("date", ""), article_data.get("title", "无标题"), extension=".md")
    filepath = os.path.join(output_dir, filename)

    if os.path.exists(filepath):
        base = filepath[:-3]
        counter = 1
        while os.path.exists(f"{base}-{counter}.md"):
            counter += 1
        filepath = f"{base}-{counter}.md"

    content = article_to_markdown(article_data, comments)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    return filepath
