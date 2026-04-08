"""
Playwright-based login and API request manager for WeChat Official Account Platform.

Architecture:
  - A single background thread runs Playwright (Chromium) continuously after login.
  - Other threads (Flask) submit API requests via a queue.
  - Playwright thread processes requests using context.request.get(), which
    automatically includes all browser session cookies — no manual cookie
    extraction needed.

This avoids the "missing wxsid cookie" problem that occurs when trying to
copy browser session cookies into the Python requests library.
"""

import base64
import queue
import re
import threading
import time
import uuid

# ── Shared state ──────────────────────────────────────────────────────────────

_lock = threading.Lock()
_stop_event = threading.Event()

_state = {
    "status": "idle",       # idle | starting | waiting_scan | success | error
    "qr_b64": None,
    "token": None,
    "error": None,
}

# Request queue: Flask threads put (req_id, url, params, extra_headers) here.
# Playwright thread picks them up, makes the request, stores result in _results.
_req_queue: queue.Queue = queue.Queue()
_results: dict = {}
_results_lock = threading.Lock()

_QR_SELECTORS = [
    ".login__type__container__scan-qrcode",
    ".qrcode_wrap img",
    ".login_qrcode_img",
    "#login_qrcode_img",
    "img[src*='qrcode']",
    "img[src*='qr']",
    ".login_qrcode",
]


# ── Public API ────────────────────────────────────────────────────────────────

def get_state() -> dict:
    with _lock:
        return dict(_state)


def is_logged_in() -> bool:
    with _lock:
        return _state["status"] == "success"


def get_token():
    with _lock:
        return _state.get("token")


def get_credentials() -> tuple:
    """Return (cookie_str, token). cookie_str is None since cookies live in Playwright context."""
    with _lock:
        return (None, _state.get("token"))


def _extract_token_from_url(url: str):
    if not url:
        return None
    m = re.search(r"[?&]token=(\d+)", url)
    return m.group(1) if m else None


def _set_token(token: str):
    with _lock:
        if _state["status"] == "success":
            _state["token"] = token


def _invalidate_login(message: str = "登录已失效，请重新扫码登录"):
    _stop_event.set()
    with _lock:
        _state.update({
            "status": "error",
            "qr_b64": None,
            "token": None,
            "error": message,
        })


def start_login():
    """Launch Playwright in a background thread and begin login flow."""
    with _lock:
        if _state["status"] in ("starting", "waiting_scan", "success"):
            return
        _state.update({
            "status": "starting",
            "qr_b64": None,
            "token": None,
            "error": None,
        })
    _stop_event.clear()
    t = threading.Thread(target=_browser_thread, daemon=True, name="wechat-playwright")
    t.start()


def cancel_login():
    _stop_event.set()
    with _lock:
        if _state["status"] not in ("success",):
            _state["status"] = "idle"


def logout():
    _stop_event.set()
    with _lock:
        _state.update({
            "status": "idle",
            "qr_b64": None,
            "token": None,
            "error": None,
        })
    # Drain pending requests
    while not _req_queue.empty():
        try:
            _req_queue.get_nowait()
        except queue.Empty:
            break


def _wait_for_result(req_id: str, timeout: int = 30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        with _results_lock:
            if req_id in _results:
                result = _results.pop(req_id)
                if isinstance(result, Exception):
                    raise result
                return result
        time.sleep(0.1)
    raise TimeoutError(f"请求超时（{timeout}s）")


def authenticated_get(url: str, params: dict, extra_headers: dict = None) -> dict:
    """Authenticated GET through live Playwright session (includes all cookies)."""
    if not is_logged_in():
        raise RuntimeError("未登录，请先扫码登录")
    req_id = str(uuid.uuid4())
    _req_queue.put(("GET", req_id, url, params, extra_headers or {}))
    return _wait_for_result(req_id)


def _sync_token(page):
    token = _extract_token_from_url(page.url)
    if token:
        _set_token(token)
        return token

    try:
        page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded", timeout=30_000)
        page.wait_for_timeout(1500)
    except Exception:
        pass

    token = _extract_token_from_url(page.url)
    if token:
        _set_token(token)
    return token


def _response_ret(data):
    if not isinstance(data, dict):
        return None
    base_resp = data.get("base_resp")
    if isinstance(base_resp, dict) and "ret" in base_resp:
        return base_resp.get("ret")
    return data.get("ret")


def navigate_and_extract_stats(article_url: str) -> dict:
    """
    Open the article URL in a new browser tab, wait for WeChat's JS to render,
    extract stats from DOM selectors or fall back to body text regex.
    Also saves a screenshot to debug_article.png for inspection.
    """
    if not is_logged_in():
        return {}
    req_id = str(uuid.uuid4())
    _req_queue.put(("NAV", req_id, article_url, {}, {}))
    try:
        raw = _wait_for_result(req_id, timeout=50)
    except Exception as e:
        print(f"[NAV] timeout/error: {e}", flush=True)
        return {}

    if not raw:
        return {}

    print(f"[NAV] raw response: {str(raw)[:400]}", flush=True)

    # Primary path: getappmsgext response was intercepted
    stat = raw.get("appmsgstat", {})
    if stat:
        result = {
            "read_num":  str(stat.get("read_num", "")),
            "like_num":  str(stat.get("like_num", "")),
            "share_num": str(stat.get("share_num", "")),
        }
        print(f"[NAV] stats from appmsgstat: {result}", flush=True)
        return result

    # Fallback: regex body text
    body = raw.get("_bodyText", "")
    read_num = like_num = share_num = ""
    if body:
        m = re.search(r'阅读\s*([\d,\.万千百+]+)', body)
        if m: read_num = m.group(1)
        m = re.search(r'(?:在看|点赞|赞)\s*([\d,\.万千百+]+)', body)
        if m: like_num = m.group(1)
        m = re.search(r'(?:转发|分享)\s*([\d,\.万千百+]+)', body)
        if m: share_num = m.group(1)

    result = {"read_num": read_num, "like_num": like_num, "share_num": share_num}
    print(f"[NAV] stats from body regex: {result}", flush=True)
    return result


# ── Background Playwright thread ──────────────────────────────────────────────

def _browser_thread():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        with _lock:
            _state.update({"status": "error", "error": "Playwright 未安装，请重新运行 setup.sh"})
        return

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1280, "height": 800},
            )
            page = context.new_page()

            # ── Phase 1: Show login QR code ───────────────────────────────
            try:
                page.goto("https://mp.weixin.qq.com/", timeout=30_000)
            except Exception:
                pass

            page.wait_for_timeout(3000)
            _capture_qr(page)

            with _lock:
                _state["status"] = "waiting_scan"

            # ── Phase 2: Wait for QR scan ─────────────────────────────────
            deadline = time.time() + 300
            last_qr_refresh = time.time()
            token = None

            while time.time() < deadline:
                if _stop_event.is_set():
                    break

                try:
                    url = page.url
                    m = re.search(r'[?&]token=(\d+)', url)
                    if m:
                        token = m.group(1)
                        # Wait for page to fully settle after login redirect
                        try:
                            page.wait_for_load_state("networkidle", timeout=10_000)
                        except Exception:
                            pass
                        page.wait_for_timeout(2000)

                        with _lock:
                            _state.update({
                                "status": "success",
                                "token": token,
                                "qr_b64": None,
                            })
                        break
                except Exception:
                    pass

                if time.time() - last_qr_refresh >= 5:
                    _capture_qr(page)
                    last_qr_refresh = time.time()

                time.sleep(1)

            if not token:
                with _lock:
                    if _state["status"] != "success":
                        _state.update({
                            "status": "idle" if _stop_event.is_set() else "error",
                            "qr_b64": None,
                            "token": None,
                            "error": None if _stop_event.is_set() else "扫码登录超时，请重试",
                        })
                browser.close()
                return

            # ── Phase 3: Process API requests via in-page fetch ───────────
            while not _stop_event.is_set():
                try:
                    method, req_id, req_url, req_params, req_headers = _req_queue.get(timeout=1)
                except queue.Empty:
                    continue

                try:
                    from urllib.parse import urlencode

                    if method == "GET":
                        params = dict(req_params)
                        if "token" in params:
                            fresh_token = _sync_token(page)
                            if not fresh_token:
                                raise RuntimeError("登录已失效，请重新扫码登录")
                            params["token"] = fresh_token
                        qs = urlencode(params)
                        full_url = f"{req_url}?{qs}"
                        js = """
                        async (url) => {
                            const resp = await fetch(url, {
                                method: 'GET',
                                credentials: 'include',
                                headers: {
                                    'X-Requested-With': 'XMLHttpRequest',
                                    'Accept': 'application/json, text/javascript, */*; q=0.01',
                                    'Accept-Language': 'zh-CN,zh;q=0.9',
                                }
                            });
                            const text = await resp.text();
                            try { return JSON.parse(text); }
                            catch(e) { return {_raw: text.slice(0, 500), _status: resp.status}; }
                        }
                        """
                        data = page.evaluate(js, full_url)
                        ret = _response_ret(data)
                        if ret in (-1, 200040):
                            _invalidate_login("登录已过期，请重新扫码登录")

                    elif method == "POST":
                        referer = req_headers.get("_referer", "https://mp.weixin.qq.com/")
                        params = dict(req_params)
                        if "token" in params:
                            fresh_token = _sync_token(page)
                            if not fresh_token:
                                raise RuntimeError("登录已失效，请重新扫码登录")
                            params["token"] = fresh_token
                        body = urlencode(params)
                        js_args = {"url": req_url, "body": body, "referer": referer}
                        js = """
                        async (p) => {
                            const resp = await fetch(p.url, {
                                method: 'POST',
                                credentials: 'include',
                                headers: {
                                    'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                                    'X-Requested-With': 'XMLHttpRequest',
                                    'Referer': p.referer,
                                    'Accept': 'application/json, text/javascript, */*; q=0.01',
                                },
                                body: p.body,
                            });
                            const text = await resp.text();
                            try { return JSON.parse(text); }
                            catch(e) { return {_raw: text.slice(0, 500), _status: resp.status}; }
                        }
                        """
                        data = page.evaluate(js, js_args)
                        ret = _response_ret(data)
                        if ret in (-1, 200040):
                            _invalidate_login("登录已过期，请重新扫码登录")

                    else:  # NAV — use context.request to fetch HTML then call getappmsgext
                        stat_json = {}
                        try:
                            MOBILE_UA = (
                                "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                                "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
                                "MicroMessenger/8.0.46(0x18002e2d) NetType/WIFI "
                                "Language/zh_CN WeChat/8.0.46"
                            )
                            # Step 1: fetch the article HTML via the authenticated
                            # browser context — this gets us appmsg_token, biz, mid, sn, idx
                            html_resp = context.request.get(
                                req_url,
                                headers={
                                    "User-Agent": MOBILE_UA,
                                    "Accept": "text/html,application/xhtml+xml,*/*",
                                    "Accept-Language": "zh-CN,zh;q=0.9",
                                    "Referer": "https://mp.weixin.qq.com/",
                                },
                                timeout=30_000,
                            )
                            html = html_resp.text()

                            # Step 2: extract required params
                            biz_m   = re.search(r'var\s+(?:biz|__biz)\s*=\s*["\']([^"\']+)["\']', html)
                            mid_m   = re.search(r'var\s+mid\s*=\s*["\']?(\d+)["\']?', html)
                            sn_m    = re.search(r'var\s+sn\s*=\s*["\']([^"\']+)["\']', html)
                            idx_m   = re.search(r'var\s+idx\s*=\s*(\d+)', html)
                            token_m = re.search(r'appmsg_token\s*=\s*["\']([^"\']{8,})["\']', html)

                            print(
                                f"[NAV] biz={'yes' if biz_m else 'NO'}  "
                                f"mid={'yes' if mid_m else 'NO'}  "
                                f"sn={'yes' if sn_m else 'NO'}  "
                                f"appmsg_token={'yes' if token_m else 'MISSING'}",
                                flush=True,
                            )

                            if biz_m and mid_m and sn_m:
                                form_data = {
                                    "__biz":        biz_m.group(1),
                                    "mid":          mid_m.group(1),
                                    "sn":           sn_m.group(1),
                                    "idx":          idx_m.group(1) if idx_m else "1",
                                    "appmsg_token": token_m.group(1) if token_m else "",
                                    "x5":           "0",
                                    "f":            "json",
                                }
                                # Step 3: POST to getappmsgext with the same session cookies
                                stats_resp = context.request.post(
                                    "https://mp.weixin.qq.com/mp/getappmsgext",
                                    form=form_data,
                                    headers={
                                        "User-Agent": MOBILE_UA,
                                        "Referer": req_url,
                                        "X-Requested-With": "XMLHttpRequest",
                                    },
                                    timeout=15_000,
                                )
                                stat_json = stats_resp.json()
                                print(f"[NAV] getappmsgext response: {str(stat_json)[:300]}", flush=True)
                            else:
                                print("[NAV] skipping getappmsgext — missing required params", flush=True)

                        except Exception as nav_err:
                            print(f"[NAV] error: {nav_err}", flush=True)

                        data = stat_json

                    with _results_lock:
                        _results[req_id] = data

                except Exception as e:
                    with _results_lock:
                        _results[req_id] = e

            browser.close()

    except Exception as e:
        with _lock:
            _state.update({"status": "error", "error": f"浏览器错误: {str(e)}"})


def _capture_qr(page) -> bool:
    try:
        for sel in _QR_SELECTORS:
            try:
                el = page.query_selector(sel)
                if el and el.is_visible():
                    data = el.screenshot(type="png")
                    with _lock:
                        _state["qr_b64"] = base64.b64encode(data).decode()
                    return True
            except Exception:
                continue

        data = page.screenshot(type="png", full_page=False)
        with _lock:
            _state["qr_b64"] = base64.b64encode(data).decode()
        return True
    except Exception:
        return False
