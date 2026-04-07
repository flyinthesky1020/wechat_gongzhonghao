import os
import re
from datetime import datetime

import markdownify


def convert_html_to_markdown(html_content: str) -> str:
    """Convert HTML content to Markdown using markdownify."""
    md = markdownify.markdownify(
        html_content,
        heading_style="ATX",    # use # style headings
        bullets="-",            # use - for bullet points
        strip=["script", "style", "iframe"],
        newline_style="backslash",
    )
    # Clean up excessive blank lines (more than 2 consecutive)
    md = re.sub(r'\n{3,}', '\n\n', md)
    return md.strip()


def sanitize_filename(date_str: str, title: str, max_length: int = 80) -> str:
    """
    Create a safe filename from date and title.
    Format: YYYY-MM-DD-title.md
    Removes characters not allowed in filenames: / \\ : * ? " < > |
    Replaces spaces with hyphens.
    Limits total length to max_length characters (before .md extension).
    """
    # Remove filesystem-unsafe characters
    safe_title = re.sub(r'[/\\:*?"<>|]', '', title)
    # Replace multiple spaces/newlines with single hyphen
    safe_title = re.sub(r'[\s]+', '-', safe_title)
    # Remove leading/trailing hyphens
    safe_title = safe_title.strip('-')

    prefix = f"{date_str}-" if date_str else ""

    # Truncate title part to fit within max_length
    max_title_len = max_length - len(prefix)
    if len(safe_title) > max_title_len:
        safe_title = safe_title[:max_title_len].rstrip('-')

    return f"{prefix}{safe_title}.md"


def format_number(value) -> str:
    """Format a number value, handling WeChat's Chinese number strings like '10万+'."""
    if value is None:
        return "0"
    if isinstance(value, int):
        return str(value)
    s = str(value).strip()
    if not s or s == "0":
        return "0"
    return s  # Return as-is for strings like "10万+" or "1000+"


def format_comments_section(comments: list) -> str:
    """
    Format a list of comment dicts into Markdown.

    Each comment dict has: nickname, create_time (Unix ts), content, like_num, reply_list
    Each reply in reply_list has: nickname, create_time, content

    Output format:
    ---
    ## 评论区

    **用户昵称** · 2024-03-15
    > 评论内容

      👍 42

      **回复者** · 2024-03-15
      > 回复内容
    """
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

        # Nested replies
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

        lines.append("")  # blank line between comments

    return "\n".join(lines)


def article_to_markdown(article_data: dict, comments: list = None) -> str:
    """
    Convert scraped article data to a complete Markdown document.

    article_data keys: title, author, date, url, content_html, reads, likes, shares, comments_count
    comments: list of comment dicts (optional)

    Returns complete Markdown string including YAML frontmatter.
    """
    title = article_data.get("title", "无标题")
    author = article_data.get("author", "")
    date = article_data.get("date", "")
    url = article_data.get("url", "")
    reads = format_number(article_data.get("reads", 0))
    likes = format_number(article_data.get("likes", 0))
    shares = format_number(article_data.get("shares", 0))
    comments_count = format_number(article_data.get("comments_count", 0))

    # YAML frontmatter
    # Escape title for YAML (wrap in quotes if it contains special chars)
    safe_title = title.replace('"', '\\"')

    safe_author = author.replace('"', '\\"')
    safe_url = url.replace('"', '\\"')

    frontmatter = f'''---
title: "{safe_title}"
author: "{safe_author}"
date: "{date}"
url: "{safe_url}"
reads: {reads}
likes: {likes}
shares: {shares}
comments_count: {comments_count}
---'''

    # Convert HTML content to Markdown
    content_html = article_data.get("content_html", "")
    content_md = convert_html_to_markdown(content_html) if content_html else "_内容为空_"

    # Comments section
    comments_md = format_comments_section(comments or [])

    # Assemble full document
    parts = [frontmatter, f"\n# {title}\n", content_md]
    if comments_md:
        parts.append(comments_md)

    return "\n".join(parts)


def save_article(article_data: dict, comments: list, output_dir: str) -> str:
    """
    Save article as Markdown file. Returns the file path.

    Creates output_dir if it doesn't exist.
    """
    os.makedirs(output_dir, exist_ok=True)

    filename = sanitize_filename(article_data.get("date", ""), article_data.get("title", "无标题"))
    filepath = os.path.join(output_dir, filename)

    # If file already exists, add a numeric suffix to avoid overwriting
    if os.path.exists(filepath):
        base = filepath[:-3]  # remove .md
        counter = 1
        while os.path.exists(f"{base}-{counter}.md"):
            counter += 1
        filepath = f"{base}-{counter}.md"

    content = article_to_markdown(article_data, comments)

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    return filepath
