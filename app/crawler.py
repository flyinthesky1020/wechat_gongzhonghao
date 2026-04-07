import hashlib
import json
import os
import random
import re
import sys
import time
from datetime import datetime, timedelta

import requests
from bs4 import BeautifulSoup


# ---------------------------------------------------------------------------
# Custom Exceptions
# ---------------------------------------------------------------------------

class CookieExpiredError(Exception): pass
class RateLimitError(Exception): pass
class ArticleNotFoundError(Exception): pass


# ---------------------------------------------------------------------------
# WeChatSession
# ---------------------------------------------------------------------------

class WeChatSession:
    BASE_HEADERS = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://mp.weixin.qq.com/",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    }

    def __init__(self, cookie=None):
        self.session = requests.Session()
        self.session.headers.update(self.BASE_HEADERS)
        if cookie:
            self.session.headers["Cookie"] = cookie
        self._last_request_time = 0

    def _wait(self):
        """Random delay between 1.5-3.0 seconds to avoid rate limiting"""
        elapsed = time.time() - self._last_request_time
        wait_time = random.uniform(1.5, 3.0)
        if elapsed < wait_time:
            time.sleep(wait_time - elapsed)
        self._last_request_time = time.time()

    def get(self, url, **kwargs):
        self._wait()
        self._last_request_time = time.time()  # Update BEFORE request, handles timeout case
        try:
            resp = self.session.get(url, timeout=30, **kwargs)
            if resp.status_code == 429:
                raise RateLimitError("请求频率过高")
            return resp
        except requests.Timeout:
            raise requests.Timeout("网络连接超时，请检查网络连接")


# ---------------------------------------------------------------------------
# Time Range Helpers
# ---------------------------------------------------------------------------

TIME_RANGES = {"7d": 7, "30d": 30, "180d": 180, "365d": 365, "all": None}


def get_since_timestamp(range_key: str) -> int:
    """Returns Unix timestamp for the start of the time range. Returns 0 for 'all'."""
    days = TIME_RANGES.get(range_key)
    if days is None:
        return 0
    return int((datetime.now() - timedelta(days=days)).timestamp())


# ---------------------------------------------------------------------------
# Article List Fetcher
# ---------------------------------------------------------------------------

def fetch_article_list(biz: str, cookie: str, since_ts: int, progress_callback=None) -> list:
    """
    Fetch all articles from a WeChat public account since a given timestamp.

    Returns list of dicts with keys: title, url, publish_time, cover_img

    WeChat API quirks:
    - general_msg_list is a JSON STRING nested inside the JSON response (needs 2x json.loads)
    - Each item can have multiple articles: app_msg_ext_info + multi_app_msg_item_list
    - ret == -1 means cookie expired
    - can_msg_continue == 0 means no more pages
    """
    session = WeChatSession(cookie)
    articles = []
    offset = 0
    max_pages = 500  # safety limit

    for page in range(max_pages):
        if progress_callback:
            progress_callback(f"正在获取文章列表... 第 {page + 1} 页")

        params = {
            "action": "getmsg",
            "__biz": biz,
            "f": "json",
            "offset": offset,
            "count": 10,
            "is_ok": 1,
        }

        resp = session.get("https://mp.weixin.qq.com/mp/profile_ext", params=params)
        try:
            data = resp.json()
        except (ValueError, Exception):
            raise CookieExpiredError("微信返回非JSON响应，可能需要重新登录或Cookie已失效")

        if data.get("ret") == -1:
            raise CookieExpiredError("Cookie已过期，请重新从Charles复制")

        if data.get("ret") != 0:
            raise Exception(f"微信API错误: {data.get('errmsg', '未知错误')}")

        # IMPORTANT: general_msg_list is a JSON string, not a JSON object
        msg_list_str = data.get("general_msg_list", "{}")
        msg_list = json.loads(msg_list_str)
        items = msg_list.get("list", [])

        if not items:
            break

        reached_time_limit = False
        for item in items:
            comm_info = item.get("comm_msg_info", {})
            publish_time = comm_info.get("datetime", 0)

            if since_ts > 0 and publish_time < since_ts:
                reached_time_limit = True
                break

            # Extract all articles from this item
            ext_info = item.get("app_msg_ext_info")
            if not ext_info:
                continue

            # First article in item
            articles.append(_extract_article_info(ext_info, publish_time))

            # Additional articles in same post
            for sub in ext_info.get("multi_app_msg_item_list", []):
                articles.append(_extract_article_info(sub, publish_time))

        if reached_time_limit or data.get("can_msg_continue") == 0:
            break

        offset += 10

    return articles


def _extract_article_info(ext_info: dict, publish_time: int) -> dict:
    """Extract article metadata from WeChat API response item."""
    return {
        "title": ext_info.get("title", "无标题"),
        "url": ext_info.get("content_url", "").replace("\\u0026", "&").replace("&amp;", "&"),
        "publish_time": publish_time,
        "cover_img": ext_info.get("cover", ""),
        "digest": ext_info.get("digest", ""),
    }


# ---------------------------------------------------------------------------
# Single Article Scraper
# ---------------------------------------------------------------------------

def scrape_single_article(url: str, output_dir: str, cookie: str = None, progress_callback=None) -> dict:
    """
    Scrape a single WeChat article and save images locally.

    Returns dict with: title, author, date, url, content_html, reads, likes, shares,
                       comments_count, comment_id, images_dir

    WeChat page quirks:
    - Metadata is embedded as JavaScript variables in <script> tags
    - Images use data-src (lazy loading), not src
    - read_num, like_num, share_num, etc. are in JS variables
    """
    session = WeChatSession(cookie)

    if progress_callback:
        progress_callback(f"正在下载文章页面...")

    resp = session.get(url)

    if resp.status_code in (404, 410):
        raise ArticleNotFoundError("文章不存在或已被删除")

    resp.encoding = 'utf-8'
    html = resp.text
    soup = BeautifulSoup(html, 'lxml')

    # Extract metadata from JavaScript variables
    metadata = _extract_js_metadata(html)

    title = metadata.get("title") or (soup.find("h1", id="activity-name") or soup.find("h2", class_="rich_media_title") or soup.new_tag("h1")).get_text(strip=True) or "无标题"
    author = metadata.get("nick_name", "")
    publish_time = metadata.get("ct", 0)
    date_str = datetime.fromtimestamp(int(publish_time)).strftime("%Y-%m-%d") if publish_time and int(str(publish_time)) > 0 else ""

    # Extract main content
    content_div = soup.find("div", id="js_content")
    if not content_div:
        content_div = soup.find("div", class_="rich_media_content")

    content_html = str(content_div) if content_div else "<p>内容提取失败</p>"

    # Download images and update src paths
    images_dir = os.path.join(output_dir, "images")
    os.makedirs(images_dir, exist_ok=True)

    if progress_callback:
        progress_callback(f"正在下载图片...")

    content_soup = BeautifulSoup(content_html, 'lxml')
    download_images(content_soup, images_dir, url, session)
    # lxml adds <html><body> wrappers - extract the original div back out
    result_div = content_soup.find("div", id="js_content") or content_soup.find("div", class_="rich_media_content")
    content_html = str(result_div) if result_div else str(content_soup)

    # Extract engagement metrics
    reads = metadata.get("read_num", 0)
    likes = metadata.get("like_num", 0)   # 在看数
    shares = metadata.get("share_num", 0)  # 转发数
    comment_id = metadata.get("appmsgid", "") or metadata.get("comment_id", "")

    return {
        "title": title,
        "author": author,
        "date": date_str,
        "url": url,
        "content_html": content_html,
        "reads": reads,
        "likes": likes,
        "shares": shares,
        "comments_count": metadata.get("comment_count", 0),
        "comment_id": str(comment_id),
        "images_dir": images_dir,
    }


# ---------------------------------------------------------------------------
# JS Metadata Extractor
# ---------------------------------------------------------------------------

def _extract_js_metadata(html: str) -> dict:
    """
    Extract metadata embedded as JavaScript variables in WeChat article HTML.

    Looks for patterns like: var nick_name = "公众号名称";
    Also handles: var read_num = 12345;
    """
    metadata = {}

    # String variables (quoted values)
    str_patterns = {
        "nick_name": r'var\s+nick_name\s*=\s*["\']([^"\']*)["\']',
        "title": r'var\s+msg_title\s*=\s*["\']([^"\']*)["\']',
        "ct": r'var\s+ct\s*=\s*["\']?(\d+)["\']?',
        "appmsgid": r'var\s+appmsgid\s*=\s*["\']?(\w+)["\']?',
        "comment_id": r'var\s+comment_id\s*=\s*["\']?(\w+)["\']?',
    }

    # Numeric variables
    num_patterns = {
        "read_num": r'["\']read_num["\']\s*:\s*(\d+)',
        "like_num": r'["\']like_num["\']\s*:\s*(\d+)',
        "share_num": r'["\']share_num["\']\s*:\s*(\d+)',
        "comment_count": r'["\']comment_count["\']\s*:\s*(\d+)',
    }

    for key, pattern in str_patterns.items():
        match = re.search(pattern, html)
        if match:
            # Unescape HTML entities and unicode escapes
            value = match.group(1)
            value = value.replace('\\u003C', '<').replace('\\u003E', '>').replace('\\u0026', '&')
            metadata[key] = value

    for key, pattern in num_patterns.items():
        match = re.search(pattern, html)
        if match:
            try:
                metadata[key] = int(match.group(1))
            except ValueError:
                metadata[key] = 0

    return metadata


# ---------------------------------------------------------------------------
# Image Downloader
# ---------------------------------------------------------------------------

def download_images(soup, images_dir: str, article_url: str, session: WeChatSession):
    """
    Download all images in the BeautifulSoup object to local directory.
    Updates src attributes in-place to local relative paths.

    WeChat uses data-src for lazy-loaded images (not src).
    Filename is MD5 hash of URL (without query params) + extension.
    """
    for img in soup.find_all("img"):
        # Prefer data-src (lazy loading) over src
        src = img.get("data-src") or img.get("src", "")

        if not src or src.startswith("data:"):  # skip base64 placeholders
            continue

        if not src.startswith("http"):
            continue

        try:
            # Generate stable filename from URL (strip query params for hash)
            url_for_hash = src.split("?")[0]

            # Guess extension from URL
            ext = _guess_image_extension(src)
            filename = hashlib.md5(url_for_hash.encode()).hexdigest()[:16] + ext
            local_path = os.path.join(images_dir, filename)

            if not os.path.exists(local_path):
                # Download with article URL as referer
                headers = {"Referer": article_url}
                img_resp = session.get(src, headers=headers)
                img_resp.raise_for_status()

                with open(local_path, "wb") as f:
                    f.write(img_resp.content)

            # Update img tag to use local path
            img["src"] = f"images/{filename}"
            if img.get("data-src"):
                img["data-src"] = f"images/{filename}"

        except Exception as e:
            # Don't abort article for failed image - just log
            print(f"[警告] 图片下载失败 {src[:50]}...: {e}", file=sys.stderr)
            continue


def _guess_image_extension(url: str) -> str:
    """Guess image file extension from URL."""
    url_path = url.split("?")[0].lower()
    # WeChat CDN uses mmbiz_png, mmbiz_jpg etc. in the URL path
    for segment, ext in [("mmbiz_png", ".png"), ("mmbiz_gif", ".gif"), ("mmbiz_webp", ".webp"), ("mmbiz_jpg", ".jpg"), ("mmbiz_jpeg", ".jpg")]:
        if segment in url_path:
            return ext
    for ext in [".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"]:
        if ext in url_path:
            return ext
    return ".jpg"  # default


# ---------------------------------------------------------------------------
# Comments (placeholder — full implementation in Task 6)
# ---------------------------------------------------------------------------

def fetch_all_comments(comment_id: str, cookie: str, progress_callback=None) -> list:
    """
    Fetch all comments for a WeChat article.

    Returns list of comment dicts with keys:
      nickname, create_time, content, like_num, reply_list

    Each reply in reply_list has: nickname, create_time, content

    WeChat Comments API:
    GET https://mp.weixin.qq.com/mp/appmsg_comment
        ?action=getcomment&content_id={comment_id}&offset=0&limit=100&f=json

    Notes:
    - Requires valid cookie
    - Returns empty list if comments disabled (empty response or missing fields)
    - `is_end` field in response indicates no more pages
    - comment_id is the `appmsgid` from the article page JS variables
    """
    if not comment_id or not cookie:
        return []

    session = WeChatSession(cookie)
    all_comments = []
    offset = 0
    limit = 100

    while True:
        if progress_callback:
            progress_callback(f"正在获取评论... 第 {offset // limit + 1} 页")

        params = {
            "action": "getcomment",
            "content_id": comment_id,
            "offset": offset,
            "limit": limit,
            "f": "json",
        }

        try:
            resp = session.get("https://mp.weixin.qq.com/mp/appmsg_comment", params=params)
        except Exception:
            break

        try:
            data = resp.json()
        except (ValueError, Exception):
            break

        if data.get("ret") != 0:
            break

        comment_list = data.get("elected_comment", [])
        if not comment_list:
            break

        for comment in comment_list:
            parsed = _parse_comment(comment)
            all_comments.append(parsed)

        if data.get("is_end") == 1 or len(comment_list) < limit:
            break

        offset += len(comment_list)

    return all_comments


def _parse_comment(comment: dict) -> dict:
    """Parse a single comment from WeChat API response."""
    replies = []
    for reply in comment.get("reply_list", {}).get("reply", []):
        replies.append({
            "nickname": reply.get("nick_name", "匿名用户"),
            "create_time": reply.get("create_time", 0),
            "content": reply.get("content", ""),
        })

    return {
        "nickname": comment.get("nick_name", "匿名用户"),
        "create_time": comment.get("create_time", 0),
        "content": comment.get("content", ""),
        "like_num": comment.get("like_num", 0),
        "reply_list": replies,
    }
