import hashlib
import http.client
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
    # Headers for regular article page requests
    BASE_HEADERS = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://mp.weixin.qq.com/",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    }

    # Extra headers required for platform AJAX API calls (searchbiz, appmsg, etc.)
    AJAX_HEADERS = {
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json, text/javascript, */*; q=0.01",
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
        self._last_request_time = time.time()
        try:
            resp = self.session.get(url, timeout=60, **kwargs)
            if resp.status_code == 429:
                raise RateLimitError("请求频率过高")
            return resp
        except requests.Timeout:
            raise requests.Timeout("网络连接超时")

    def ajax_get(self, url, **kwargs):
        """GET with AJAX headers — used for platform cgi-bin API calls."""
        extra = dict(kwargs)
        headers = dict(self.AJAX_HEADERS)
        headers.update(extra.pop("headers", {}))
        return self.get(url, headers=headers, **extra)


# ---------------------------------------------------------------------------
# Time Range Helpers
# ---------------------------------------------------------------------------

TIME_RANGES = {"7d": 7, "30d": 30, "180d": 180, "365d": 365, "all": None}


def get_since_timestamp(range_key: str) -> int:
    """Returns Unix timestamp for the start of the time range. Returns 0 for 'all'.
    Also accepts 'custom_N' where N is the number of days."""
    if range_key.startswith("custom_"):
        try:
            days = int(range_key[7:])
            return int((datetime.now() - timedelta(days=days)).timestamp())
        except ValueError:
            return 0
    days = TIME_RANGES.get(range_key)
    if days is None:
        return 0
    return int((datetime.now() - timedelta(days=days)).timestamp())


# ---------------------------------------------------------------------------
# Account Search  (公众平台 API — 需要 Cookie + Token)
# ---------------------------------------------------------------------------

def search_account(query: str, token: str) -> list:
    """
    Search for WeChat public accounts by name via the official account platform.
    Uses the live Playwright browser session (no cookie extraction needed).

    Returns a list of account dicts with: fakeid, nickname, alias, round_head_img
    """
    from .auth import authenticated_get

    params = {
        "action": "search_biz",
        "query": query,
        "token": token,
        "lang": "zh_CN",
        "f": "json",
        "ajax": "1",
        "random": str(random.random()),
        "count": "5",
        "begin": "0",
    }

    data = authenticated_get("https://mp.weixin.qq.com/cgi-bin/searchbiz", params)

    base_resp = data.get("base_resp", {})
    ret = base_resp.get("ret", -1)

    if ret == -1:
        raise CookieExpiredError("登录已过期，请重新扫码登录")
    if ret != 0:
        raise Exception(f"搜索失败: {base_resp.get('err_msg', '未知错误')} (ret={ret})")

    return data.get("list", [])


# ---------------------------------------------------------------------------
# Article List Fetcher  (公众平台 API)
# ---------------------------------------------------------------------------

def fetch_article_list(fakeid: str, token: str, since_ts: int, progress_callback=None, stop_check=None) -> list:
    """
    Fetch all articles from a WeChat public account since a given timestamp.

    stop_check: optional callable; returns True to cancel, "pause" to pause.
    Returns list of dicts with keys: title, url, publish_time, cover_img, digest,
                                      reads, likes, comments_count
    """
    from .auth import authenticated_get

    articles = []
    begin = 0
    count = 5
    max_pages = 500
    rate_limit_wait = 120  # seconds, doubles on each hit

    for page in range(max_pages):
        # --- pause / cancel check ---
        if stop_check:
            while True:
                sig = stop_check()
                if sig == "cancel":
                    return articles
                if sig == "pause":
                    time.sleep(1)
                    continue
                break

        if progress_callback:
            progress_callback(f"正在获取文章列表... 第 {page + 1} 页")

        params = {
            "action": "list_ex",
            "begin": begin,
            "count": count,
            "fakeid": fakeid,
            "type": "9",
            "token": token,
            "lang": "zh_CN",
            "f": "json",
            "ajax": "1",
            "random": str(random.random()),
        }

        data = authenticated_get("https://mp.weixin.qq.com/cgi-bin/appmsg", params)

        base_resp = data.get("base_resp", {})
        ret = base_resp.get("ret", -1)

        if ret == -1:
            raise CookieExpiredError("登录已过期，请重新扫码登录")
        if ret == 200013:
            if progress_callback:
                progress_callback(f"⚠ 列表API限速，等待 {rate_limit_wait} 秒后继续...")
            time.sleep(rate_limit_wait)
            rate_limit_wait = min(rate_limit_wait * 2, 600)
            begin = max(0, begin - count)  # retry this page
            continue
        if ret != 0:
            raise Exception(f"微信API错误: {base_resp.get('err_msg', '未知错误')} (ret={ret})")

        rate_limit_wait = 120  # reset on success
        app_msg_list = data.get("app_msg_list", [])

        if not app_msg_list:
            break

        reached_time_limit = False
        for item in app_msg_list:
            publish_time = item.get("update_time", 0)

            if since_ts > 0 and publish_time < since_ts:
                reached_time_limit = True
                break

            articles.append({
                "title": item.get("title", "无标题"),
                "url": item.get("link", ""),
                "publish_time": publish_time,
                "cover_img": item.get("cover", ""),
                "digest": item.get("digest", ""),
                # engagement stats directly from management API (may be 0 if not available)
                "reads": item.get("read_num", 0),
                "likes": item.get("like_num", 0),
                "comments_count": item.get("comment_num", item.get("comment_count", 0)),
            })

        if reached_time_limit:
            break

        total_count = data.get("app_msg_cnt", 0)
        begin += count
        if begin >= total_count:
            break

        # Human-like delay between list pages
        if page > 0 and page % 5 == 0:
            # Every 5 pages, take a longer breather (simulating "checking what was found")
            pause = random.uniform(20, 40)
            if progress_callback:
                progress_callback(f"  稍作停顿 {pause:.0f} 秒（避免触发限制）...")
            time.sleep(pause)
        else:
            time.sleep(random.uniform(3, 8))

    return articles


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

    # Try to get live engagement stats via getappmsgext API
    live_stats = fetch_article_stats(html, url, session)
    if live_stats.get("read_num"):
        reads = live_stats["read_num"]
    if live_stats.get("like_num"):
        likes = live_stats["like_num"]
    if live_stats.get("share_num"):
        shares = live_stats["share_num"]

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
# Engagement Stats via getappmsgext
# ---------------------------------------------------------------------------

def fetch_article_stats(html: str, article_url: str, session: "WeChatSession") -> dict:
    """
    Get engagement stats (reads, likes, shares) by opening the article URL in
    the authenticated Playwright browser and reading the DOM after JS renders.

    WeChat renders these numbers via JavaScript — they are NOT in the static HTML.
    The only reliable way to get them is to let a real browser load the page.

    Returns dict with read_num, like_num, share_num as strings
    (WeChat may format them as '10万+', '1000+', etc.).
    """
    try:
        from .auth import navigate_and_extract_stats, is_logged_in
        if not is_logged_in():
            return {}
        result = navigate_and_extract_stats(article_url)
        print(
            f"[stats] reads={result.get('read_num','')}  "
            f"likes={result.get('like_num','')}  "
            f"shares={result.get('share_num','')}",
            file=sys.stderr,
        )
        return result
    except Exception as e:
        print(f"[stats] nav failed: {e}", file=sys.stderr)
        return {}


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

    # Numeric variables — WeChat uses several different embedding formats
    num_patterns = {
        # JSON-style: "read_num": 1234
        "read_num": r'"read_num"\s*:\s*(\d+)',
        "like_num": r'"like_num"\s*:\s*(\d+)',
        "share_num": r'"share_num"\s*:\s*(\d+)',
        "comment_count": r'"comment_count"\s*:\s*(\d+)',
        # Fallback: var read_num = 1234; (older style)
        "_read_num_var": r'var\s+read_num\s*=\s*(\d+)',
        "_like_num_var": r'var\s+like_num\s*=\s*(\d+)',
    }

    for key, pattern in str_patterns.items():
        match = re.search(pattern, html)
        if match:
            value = match.group(1)
            value = value.replace('\\u003C', '<').replace('\\u003E', '>').replace('\\u0026', '&')
            metadata[key] = value

    for key, pattern in num_patterns.items():
        match = re.search(pattern, html)
        if match:
            try:
                val = int(match.group(1))
            except ValueError:
                val = 0
            # Map fallback var-style keys to canonical names
            if key == "_read_num_var" and "read_num" not in metadata:
                metadata["read_num"] = val
            elif key == "_like_num_var" and "like_num" not in metadata:
                metadata["like_num"] = val
            elif not key.startswith("_"):
                metadata[key] = val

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
        src = img.get("data-src") or img.get("src", "")

        if not src or src.startswith("data:"):
            continue

        if not src.startswith("http"):
            continue

        try:
            url_for_hash = src.split("?")[0]
            ext = _guess_image_extension(src)
            filename = hashlib.md5(url_for_hash.encode()).hexdigest()[:16] + ext
            local_path = os.path.join(images_dir, filename)

            if not os.path.exists(local_path):
                headers = {"Referer": article_url}
                img_resp = session.get(src, headers=headers)
                img_resp.raise_for_status()

                with open(local_path, "wb") as f:
                    f.write(img_resp.content)

            img["src"] = f"images/{filename}"
            if img.get("data-src"):
                img["data-src"] = f"images/{filename}"

        except Exception as e:
            print(f"[警告] 图片下载失败 {src[:50]}...: {e}", file=sys.stderr)
            continue


def _guess_image_extension(url: str) -> str:
    """Guess image file extension from URL."""
    url_path = url.split("?")[0].lower()
    for segment, ext in [("mmbiz_png", ".png"), ("mmbiz_gif", ".gif"), ("mmbiz_webp", ".webp"), ("mmbiz_jpg", ".jpg"), ("mmbiz_jpeg", ".jpg")]:
        if segment in url_path:
            return ext
    for ext in [".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"]:
        if ext in url_path:
            return ext
    return ".jpg"


# ---------------------------------------------------------------------------
# Comments Fetcher
# ---------------------------------------------------------------------------

def fetch_all_comments(comment_id: str, cookie: str = None, progress_callback=None) -> list:
    """
    Fetch all comments for a WeChat article.

    Returns list of comment dicts with keys:
      nickname, create_time, content, like_num, reply_list

    WeChat Comments API:
    GET https://mp.weixin.qq.com/mp/appmsg_comment
        ?action=getcomment&content_id={comment_id}&offset=0&limit=100&f=json
    """
    if not comment_id:
        return []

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
            if cookie:
                session = WeChatSession(cookie)
                resp = session.get("https://mp.weixin.qq.com/mp/appmsg_comment", params=params)
                data = resp.json()
            else:
                from .auth import authenticated_get
                data = authenticated_get("https://mp.weixin.qq.com/mp/appmsg_comment", params)
        except Exception:
            break

        if data.get("ret") == -1:
            raise CookieExpiredError("登录已过期，请重新扫码登录")
        if data.get("ret") != 0:
            break

        comment_list = data.get("elected_comment", [])
        if not comment_list:
            break

        for comment in comment_list:
            all_comments.append(_parse_comment(comment))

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
