import http.client
import json
import os
import random
import re
import subprocess
import threading
import time
import uuid

import requests

# Network errors that warrant a retry rather than a skip
_NETWORK_ERRORS = (
    requests.Timeout,
    requests.ConnectionError,
    http.client.IncompleteRead,
    http.client.RemoteDisconnected,
)
from datetime import datetime

from flask import Flask, Response, jsonify, render_template, request

from .auth import (
    get_state as get_login_state,
    get_credentials,
    is_logged_in,
    start_login,
    cancel_login,
    logout,
)
from .crawler import (
    ArticleNotFoundError,
    CookieExpiredError,
    RateLimitError,
    fetch_article_list,
    get_since_timestamp,
    scrape_single_article,
    fetch_all_comments,
    search_account,
)
from .converter import save_article

app = Flask(__name__)

# In-memory job store: {job_id: {status, percent, messages, results, error}}
jobs = {}
_jobs_lock = threading.Lock()

OUTPUT_BASE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output")


# ── Pages ─────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


# ── Login ─────────────────────────────────────────────────────────────────────

@app.route("/api/login/start", methods=["POST"])
def login_start():
    """Launch headless browser and begin QR code login."""
    start_login()
    return jsonify({"success": True})


@app.route("/api/login/status")
def login_status():
    """Return current login state including QR code image."""
    state = get_login_state()
    return jsonify({
        "status": state["status"],
        "qr_b64": state["qr_b64"],
        "logged_in": state["status"] == "success",
        "error": state["error"],
    })


@app.route("/api/debug/credentials")
def debug_credentials():
    """Debug: show stored token and first 80 chars of cookie."""
    from .auth import get_state as _gs
    s = _gs()
    cookie = s.get("cookie_str") or ""
    token = s.get("token") or ""
    return jsonify({
        "status": s["status"],
        "token": token,
        "token_len": len(token),
        "cookie_preview": cookie[:120] + "..." if len(cookie) > 120 else cookie,
        "cookie_len": len(cookie),
    })


@app.route("/api/debug/raw-search")
def debug_raw_search():
    """Debug: make raw searchbiz call and return full response."""
    import requests as _req
    from .auth import get_credentials as _gc
    import random as _r
    cookie, token = _gc()
    if not cookie:
        return jsonify({"error": "not logged in"})
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://mp.weixin.qq.com/",
        "Cookie": cookie,
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    params = {
        "action": "search_biz",
        "query": "人民日报",
        "token": token,
        "lang": "zh_CN",
        "f": "json",
        "ajax": "1",
        "random": str(_r.random()),
        "count": "5",
        "begin": "0",
    }
    try:
        resp = _req.get("https://mp.weixin.qq.com/cgi-bin/searchbiz",
                        headers=headers, params=params, timeout=15)
        return jsonify({"status_code": resp.status_code, "body": resp.json()})
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/login/cancel", methods=["POST"])
def login_cancel():
    cancel_login()
    return jsonify({"success": True})


@app.route("/api/login/logout", methods=["POST"])
def login_logout():
    logout()
    return jsonify({"success": True})


# ── Account search ────────────────────────────────────────────────────────────

@app.route("/api/search-account", methods=["POST"])
def search_account_api():
    """Search for public accounts by name. Uses stored login credentials."""
    if not is_logged_in():
        return jsonify({"success": False, "message": "请先扫码登录"}), 401

    data = request.get_json(force=True)
    query = data.get("query", "").strip()

    if not query:
        return jsonify({"success": False, "message": "请输入公众号名称"}), 400

    _, token = get_credentials()

    try:
        accounts = search_account(query, token)
        simplified = [
            {
                "fakeid": a.get("fakeid", ""),
                "nickname": a.get("nickname", ""),
                "alias": a.get("alias", ""),
                "round_head_img": a.get("round_head_img", ""),
                "service_type": a.get("service_type", 0),
            }
            for a in accounts[:5]
        ]
        return jsonify({"success": True, "accounts": simplified})
    except CookieExpiredError:
        logout()
        return jsonify({"success": False, "message": "登录已过期，请重新扫码登录"}), 401
    except Exception as e:
        return jsonify({"success": False, "message": f"搜索失败: {str(e)}"}), 500


# ── Single article ────────────────────────────────────────────────────────────

@app.route("/api/scrape/single", methods=["POST"])
def scrape_single():
    """Scrape a single WeChat article. Cookie is optional (from login session)."""
    data = request.get_json(force=True)
    url = data.get("url", "").strip()

    if not url:
        return jsonify({"success": False, "message": "请提供文章URL"}), 400
    if "mp.weixin.qq.com" not in url:
        return jsonify({"success": False, "message": "URL格式不正确，应为 mp.weixin.qq.com/s/..."}), 400

    # Use stored login cookie if available
    cookie, _ = get_credentials()

    output_dir = os.path.join(OUTPUT_BASE, "_单篇文章")
    os.makedirs(output_dir, exist_ok=True)

    try:
        article_data = scrape_single_article(url, output_dir, cookie)
        comments = []
        if cookie and article_data.get("comment_id"):
            try:
                comments = fetch_all_comments(article_data["comment_id"], cookie)
                if comments:
                    article_data["comments_count"] = len(comments)
            except Exception:
                pass

        filepath = save_article(article_data, comments, output_dir)

        return jsonify({
            "success": True,
            "message": "文章已保存",
            "file": filepath,
            "title": article_data.get("title"),
            "author": article_data.get("author"),
            "date": article_data.get("date"),
            "reads": article_data.get("reads"),
            "likes": article_data.get("likes"),
        })
    except ArticleNotFoundError as e:
        return jsonify({"success": False, "message": str(e)}), 404
    except CookieExpiredError:
        logout()
        return jsonify({"success": False, "message": "登录已过期，请重新扫码登录"}), 401
    except Exception as e:
        return jsonify({"success": False, "message": f"爬取失败: {str(e)}"}), 500


# ── Batch scrape ──────────────────────────────────────────────────────────────

@app.route("/api/scrape/batch", methods=["POST"])
def scrape_batch():
    """Start a batch scrape job. Uses stored login credentials."""
    if not is_logged_in():
        return jsonify({"success": False, "message": "请先扫码登录"}), 401

    data = request.get_json(force=True)
    fakeid = data.get("fakeid", "").strip()
    account_name = data.get("account_name", "").strip() or "未知公众号"
    time_range = data.get("time_range", "30d")

    if not fakeid:
        return jsonify({"success": False, "message": "请先搜索并选择公众号"}), 400
    valid_presets = ("7d", "30d", "180d", "365d", "all")
    if time_range not in valid_presets and not (
        time_range.startswith("custom_") and time_range[7:].isdigit()
    ):
        return jsonify({"success": False, "message": "时间范围无效"}), 400

    cookie, token = get_credentials()  # cookie may be None (lives in Playwright context)

    # Clean up old completed jobs (older than 30 minutes)
    cutoff = datetime.now().timestamp() - 1800
    with _jobs_lock:
        old = [
            jid for jid, j in jobs.items()
            if j.get("status") in ("done", "error")
            and datetime.fromisoformat(j.get("started_at", datetime.now().isoformat())).timestamp() < cutoff
        ]
        for jid in old:
            del jobs[jid]

    job_id = str(uuid.uuid4())
    jobs[job_id] = {
        "status": "running",
        "percent": 0,
        "messages": [],
        "results": [],
        "error": None,
        "started_at": datetime.now().isoformat(),
        "pause_requested": False,
        "cancel_requested": False,
    }

    thread = threading.Thread(
        target=_run_batch_job,
        args=(job_id, token, cookie, fakeid, account_name, time_range),
        daemon=True,
    )
    thread.start()

    return jsonify({"success": True, "job_id": job_id})


def _interruptible_sleep(seconds: int, stop_check):
    """Sleep in 1-second increments so cancel requests are noticed promptly."""
    for _ in range(int(seconds)):
        if stop_check() == "cancel":
            break
        time.sleep(1)


def _retry_article(job, article_meta, article_url, output_dir, cookie, log):
    """Attempt one retry of a failed article download."""
    try:
        article_data = scrape_single_article(article_url, output_dir, cookie)
        for field in ("reads", "likes", "comments_count"):
            if not article_data.get(field):
                article_data[field] = article_meta.get(field, 0)
        retry_comments = []
        try:
            retry_comments = fetch_all_comments(article_data.get("comment_id", ""), cookie)
            if retry_comments:
                article_data["comments_count"] = len(retry_comments)
        except Exception:
            pass
        filepath = save_article(article_data, retry_comments, output_dir)
        job["results"].append({
            "title": article_data.get("title"),
            "date": article_data.get("date"),
            "file": filepath,
            "reads": article_data.get("reads", 0),
            "likes": article_data.get("likes", 0),
        })
        log(f"  ✓ 重试成功 | 阅读 {article_data.get('reads',0)}  点赞 {article_data.get('likes',0)}")
    except Exception as retry_e:
        log(f"  ✗ 重试仍失败，跳过: {str(retry_e)[:100]}")


def _run_batch_job(job_id: str, token: str, cookie: str, fakeid: str, account_name: str, time_range: str):
    job = jobs[job_id]
    output_dir = os.path.join(OUTPUT_BASE, _safe_dirname(account_name))

    def log(msg: str, percent: int = None):
        with _jobs_lock:
            job["messages"].append(msg)
            if percent is not None:
                job["percent"] = percent

    def stop_check():
        """Returns 'cancel', 'pause', or None."""
        with _jobs_lock:
            if job.get("cancel_requested"):
                return "cancel"
            if job.get("pause_requested"):
                return "pause"
        return None

    def wait_if_paused():
        """Block until unpaused or cancelled. Returns True if cancelled."""
        while True:
            sig = stop_check()
            if sig == "cancel":
                return True
            if sig != "pause":
                return False
            time.sleep(1)

    try:
        log("正在获取文章列表...", 0)
        since_ts = get_since_timestamp(time_range)
        articles = fetch_article_list(fakeid, token, since_ts,
                                      progress_callback=log, stop_check=stop_check)

        if stop_check() == "cancel":
            log("任务已取消", job["percent"])
            job["status"] = "cancelled"
            return

        if not articles:
            log("未找到符合条件的文章", 100)
            job["status"] = "done"
            return

        log(f"共找到 {len(articles)} 篇文章，开始下载...", 5)
        total = len(articles)
        rate_limit_wait = 90  # seconds, grows on repeated rate limits

        for i, article_meta in enumerate(articles):
            # --- pause / cancel check before each article ---
            if wait_if_paused():
                log("任务已取消", job["percent"])
                job["status"] = "cancelled"
                return

            article_url = article_meta.get("url", "")
            article_title = article_meta.get("title", "无标题")

            if not article_url:
                log(f"[{i+1}/{total}] 跳过（无URL）: {article_title}")
                continue

            log(f"[{i+1}/{total}] 正在处理: 《{article_title}》")
            job["percent"] = 5 + int(90 * (i / total))

            # Human-like delay: every 10 articles take a longer break
            if i > 0:
                if i % 10 == 0:
                    pause = random.uniform(45, 90)
                    log(f"  ⏸ 已处理 {i} 篇，稍作停顿 {pause:.0f} 秒...")
                    for _ in range(int(pause)):
                        if stop_check() == "cancel":
                            break
                        time.sleep(1)
                else:
                    time.sleep(random.uniform(8, 20))

            try:
                article_data = scrape_single_article(article_url, output_dir, cookie)

                # Merge engagement stats: prefer page-scraped data if non-zero,
                # fall back to what the management API already gave us
                for field in ("reads", "likes", "comments_count"):
                    if not article_data.get(field):
                        article_data[field] = article_meta.get(field, 0)

                comments = fetch_all_comments(article_data.get("comment_id", ""), cookie)
                if comments:
                    article_data["comments_count"] = len(comments)

                filepath = save_article(article_data, comments, output_dir)
                job["results"].append({
                    "title": article_data.get("title"),
                    "date": article_data.get("date"),
                    "file": filepath,
                    "reads": article_data.get("reads", 0),
                    "likes": article_data.get("likes", 0),
                })
                reads = article_data.get("reads", 0)
                likes = article_data.get("likes", 0)
                log(f"  ✓ 已保存 | 阅读 {reads}  点赞 {likes}")
                rate_limit_wait = 90  # reset on success

            except ArticleNotFoundError:
                log(f"  ✗ 文章已删除，跳过")
            except CookieExpiredError as e:
                log(f"  ✗ 登录已过期，请重新扫码登录")
                job["status"] = "error"
                job["error"] = str(e)
                return
            except RateLimitError:
                log(f"  ⚠ 触发限速，等待 {rate_limit_wait} 秒后重试...")
                _interruptible_sleep(rate_limit_wait, stop_check)
                rate_limit_wait = min(rate_limit_wait * 2, 600)
                _retry_article(job, article_meta, article_url, output_dir, cookie, log)
            except Exception as e:
                # Catch IncompleteRead, RemoteDisconnected, Timeout, etc. by name
                err_str = str(e)
                is_network = isinstance(e, _NETWORK_ERRORS) or any(
                    kw in err_str for kw in (
                        'IncompleteRead', 'RemoteDisconnected', 'Connection broken',
                        'timed out', 'Timeout', 'ConnectionReset', 'ConnectionError',
                    )
                )
                if is_network:
                    log(f"  ⚠ 网络错误（{err_str[:60]}），等待 30 秒后重试...")
                    _interruptible_sleep(30, stop_check)
                    _retry_article(job, article_meta, article_url, output_dir, cookie, log)
                else:
                    log(f"  ✗ 处理失败，跳过: {err_str[:120]}")

        log(f"完成！共保存 {len(job['results'])} 篇文章", 100)
        log(f"文件保存至: {output_dir}")
        job["status"] = "done"

    except CookieExpiredError as e:
        job["error"] = str(e)
        job["status"] = "error"
        log(f"错误: {e}")
    except Exception as e:
        job["error"] = str(e)
        job["status"] = "error"
        log(f"批量爬取失败: {str(e)}")


# ── Job control ───────────────────────────────────────────────────────────────

@app.route("/api/scrape/pause/<job_id>", methods=["POST"])
def pause_job(job_id: str):
    with _jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify({"success": False, "message": "任务不存在"}), 404
        if job["status"] not in ("running", "paused"):
            return jsonify({"success": False, "message": "任务未在运行中"}), 400
        currently_paused = job.get("pause_requested", False)
        job["pause_requested"] = not currently_paused
        job["status"] = "paused" if job["pause_requested"] else "running"
    action = "已暂停" if job["pause_requested"] else "已继续"
    return jsonify({"success": True, "paused": job["pause_requested"], "message": action})


@app.route("/api/scrape/cancel/<job_id>", methods=["POST"])
def cancel_job(job_id: str):
    with _jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify({"success": False, "message": "任务不存在"}), 404
        if job["status"] in ("done", "error", "cancelled"):
            return jsonify({"success": False, "message": "任务已结束"}), 400
        job["cancel_requested"] = True
        job["pause_requested"] = False  # unpause so the loop can see cancel
    return jsonify({"success": True, "message": "取消请求已发送"})


# ── Progress stream ───────────────────────────────────────────────────────────

@app.route("/api/progress/<job_id>")
def progress_stream(job_id: str):
    def generate():
        sent_count = 0
        while True:
            if job_id not in jobs:
                yield "event: error\ndata: {\"message\": \"任务不存在\"}\n\n"
                return

            job = jobs[job_id]
            with _jobs_lock:
                new_messages = list(job["messages"][sent_count:])
                current_status = job["status"]
                current_percent = job["percent"]
                current_results = list(job.get("results", []))
                current_error = job.get("error")
                is_paused = job.get("pause_requested", False)

            for msg in new_messages:
                payload = json.dumps({
                    "type": "log", "message": msg,
                    "percent": current_percent, "paused": is_paused
                }, ensure_ascii=False)
                yield f"data: {payload}\n\n"
            sent_count += len(new_messages)

            # Always send a heartbeat so the frontend knows current state
            heartbeat = json.dumps({
                "type": "heartbeat", "percent": current_percent, "paused": is_paused
            }, ensure_ascii=False)
            yield f"data: {heartbeat}\n\n"

            if current_status == "done":
                payload = json.dumps({"results": current_results, "percent": 100}, ensure_ascii=False)
                yield f"event: done\ndata: {payload}\n\n"
                return

            if current_status in ("error", "cancelled"):
                payload = json.dumps({"message": current_error or "任务已取消"}, ensure_ascii=False)
                yield f"event: error\ndata: {payload}\n\n"
                return

            time.sleep(0.5)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# ── Utilities ─────────────────────────────────────────────────────────────────

@app.route("/logs")
def view_logs():
    """Quick browser-viewable log tail."""
    try:
        with open("/tmp/wechat_server.log", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except FileNotFoundError:
        content = "（暂无日志）"
    # Strip ANSI colour codes
    content = re.sub(r'\x1b\[[0-9;]*m', '', content)
    lines = content.splitlines()[-200:]   # last 200 lines
    html_lines = "\n".join(
        f'<span style="color:{"#f55" if "[NAV]" in l or "ERROR" in l.upper() else "#0a0" if "OK" in l or "✓" in l else "#ccc"}">{l}</span>'
        for l in lines
    )
    return (
        f'<!doctype html><html><head><meta charset="utf-8">'
        f'<title>服务器日志</title>'
        f'<style>body{{background:#111;font:13px monospace;padding:16px}}'
        f'pre{{white-space:pre-wrap;word-break:break-all}}'
        f'</style></head><body>'
        f'<p style="color:#888">最新 200 行 · <a href="/logs" style="color:#58f">刷新</a></p>'
        f'<pre>{html_lines}</pre></body></html>'
    ), 200, {"Content-Type": "text/html; charset=utf-8"}


@app.route("/api/open-folder")
def open_folder():
    os.makedirs(OUTPUT_BASE, exist_ok=True)
    result = subprocess.run(["open", OUTPUT_BASE], capture_output=True)
    if result.returncode != 0:
        return jsonify({"success": False, "message": "无法打开文件夹"})
    return jsonify({"success": True})


def _safe_dirname(name: str) -> str:
    safe = re.sub(r'[/\\:*?"<>|]', '', name)
    safe = safe.strip() or "未知公众号"
    return os.path.basename(safe)


if __name__ == "__main__":
    os.makedirs(OUTPUT_BASE, exist_ok=True)
    port = int(os.environ.get("PORT", 5000))
    app.run(debug=True, host="127.0.0.1", port=port, threaded=True)
