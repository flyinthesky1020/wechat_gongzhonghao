import json
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime

from flask import Flask, Response, jsonify, render_template, request

from .crawler import (
    ArticleNotFoundError,
    CookieExpiredError,
    RateLimitError,
    fetch_article_list,
    get_since_timestamp,
    scrape_single_article,
    fetch_all_comments,
)
from .converter import save_article

app = Flask(__name__)

# In-memory job store: {job_id: {status, percent, messages, results, error}}
jobs = {}
_jobs_lock = threading.Lock()

OUTPUT_BASE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output")


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/validate-cookie", methods=["POST"])
def validate_cookie():
    """Test if a cookie is still valid by making a lightweight API call."""
    data = request.get_json(force=True)
    cookie = data.get("cookie", "").strip()
    biz = data.get("biz", "").strip()

    if not cookie or not biz:
        return jsonify({"valid": False, "message": "请提供Cookie和公众号__biz参数"})

    try:
        from .crawler import WeChatSession
        session = WeChatSession(cookie)
        params = {"action": "getmsg", "__biz": biz, "f": "json", "offset": 0, "count": 1, "is_ok": 1}
        resp = session.get("https://mp.weixin.qq.com/mp/profile_ext", params=params)
        result = resp.json()

        if result.get("ret") == -1:
            return jsonify({"valid": False, "message": "Cookie已过期，请重新从Charles复制"})
        if result.get("ret") == 0:
            return jsonify({"valid": True, "message": "Cookie有效 ✓"})
        return jsonify({"valid": False, "message": f"验证失败: {result.get('errmsg', '未知错误')}"})
    except CookieExpiredError as e:
        return jsonify({"valid": False, "message": str(e)})
    except Exception as e:
        return jsonify({"valid": False, "message": f"验证出错: {str(e)}"})


@app.route("/api/scrape/single", methods=["POST"])
def scrape_single():
    """Scrape a single WeChat article synchronously. Returns file path on success."""
    data = request.get_json(force=True)
    url = data.get("url", "").strip()
    cookie = data.get("cookie", "").strip() or None

    if not url:
        return jsonify({"success": False, "message": "请提供文章URL"}), 400

    if "mp.weixin.qq.com" not in url:
        return jsonify({"success": False, "message": "URL格式不正确，应为 mp.weixin.qq.com/s/..."}), 400

    output_dir = os.path.join(OUTPUT_BASE, "_单篇文章")
    os.makedirs(output_dir, exist_ok=True)

    try:
        article_data = scrape_single_article(url, output_dir, cookie)
        comments = []
        if cookie and article_data.get("comment_id"):
            try:
                comments = fetch_all_comments(article_data.get("comment_id", ""), cookie)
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
            "shares": article_data.get("shares"),
        })
    except ArticleNotFoundError as e:
        return jsonify({"success": False, "message": str(e)}), 404
    except CookieExpiredError as e:
        return jsonify({"success": False, "message": str(e)}), 401
    except Exception as e:
        return jsonify({"success": False, "message": f"爬取失败: {str(e)}"}), 500


@app.route("/api/scrape/batch", methods=["POST"])
def scrape_batch():
    """Start a batch scrape job. Returns job_id immediately."""
    data = request.get_json(force=True)
    cookie = data.get("cookie", "").strip()
    biz = data.get("biz", "").strip()
    account_name = data.get("account_name", "").strip() or "未知公众号"
    time_range = data.get("time_range", "30d")

    if not cookie:
        return jsonify({"success": False, "message": "请提供Cookie"}), 400
    if not biz:
        return jsonify({"success": False, "message": "请提供公众号__biz参数"}), 400
    if time_range not in ("7d", "30d", "180d", "365d", "all"):
        return jsonify({"success": False, "message": "时间范围无效"}), 400

    # Clean up old completed jobs (older than 30 minutes)
    cutoff = datetime.now().timestamp() - 1800
    with _jobs_lock:
        old_job_ids = [
            jid for jid, j in jobs.items()
            if j.get("status") in ("done", "error")
            and datetime.fromisoformat(j.get("started_at", datetime.now().isoformat())).timestamp() < cutoff
        ]
        for jid in old_job_ids:
            del jobs[jid]

    job_id = str(uuid.uuid4())
    jobs[job_id] = {
        "status": "running",
        "percent": 0,
        "messages": [],
        "results": [],
        "error": None,
        "started_at": datetime.now().isoformat(),
    }

    thread = threading.Thread(
        target=_run_batch_job,
        args=(job_id, cookie, biz, account_name, time_range),
        daemon=True,
    )
    thread.start()

    return jsonify({"success": True, "job_id": job_id})


def _run_batch_job(job_id: str, cookie: str, biz: str, account_name: str, time_range: str):
    """Background thread: fetch article list, scrape each article, save Markdown."""
    job = jobs[job_id]
    output_dir = os.path.join(OUTPUT_BASE, _safe_dirname(account_name))

    def log(msg: str, percent: int = None):
        with _jobs_lock:
            job["messages"].append(msg)
            if percent is not None:
                job["percent"] = percent

    try:
        log("正在获取文章列表...", 0)
        since_ts = get_since_timestamp(time_range)
        articles = fetch_article_list(biz, cookie, since_ts, progress_callback=log)

        if not articles:
            log("未找到符合条件的文章", 100)
            job["status"] = "done"
            return

        log(f"共找到 {len(articles)} 篇文章，开始下载...", 5)

        total = len(articles)
        for i, article_meta in enumerate(articles):
            article_url = article_meta.get("url", "")
            article_title = article_meta.get("title", "无标题")

            if not article_url:
                log(f"[{i+1}/{total}] 跳过（无URL）: {article_title}")
                continue

            log(f"[{i+1}/{total}] 正在处理: 《{article_title}》")
            percent = 5 + int(90 * (i / total))
            job["percent"] = percent

            try:
                article_data = scrape_single_article(article_url, output_dir, cookie)
                comments = fetch_all_comments(article_data.get("comment_id", ""), cookie)
                if comments:
                    article_data["comments_count"] = len(comments)

                filepath = save_article(article_data, comments, output_dir)
                job["results"].append({
                    "title": article_data.get("title"),
                    "date": article_data.get("date"),
                    "file": filepath,
                    "reads": article_data.get("reads"),
                    "likes": article_data.get("likes"),
                })
                log(f"  ✓ 已保存: {os.path.basename(filepath)}")

            except ArticleNotFoundError:
                log(f"  ✗ 文章已删除，跳过")
            except CookieExpiredError as e:
                log(f"  ✗ {e}")
                job["status"] = "error"
                job["error"] = str(e)
                return
            except RateLimitError as e:
                log(f"  ⚠ 请求频率过高，等待60秒...")
                time.sleep(60)
                # Retry once
                try:
                    article_data = scrape_single_article(article_url, output_dir, cookie)
                    retry_comments = []
                    try:
                        retry_comments = fetch_all_comments(article_data.get("comment_id", ""), cookie)
                        if retry_comments:
                            article_data["comments_count"] = len(retry_comments)
                    except Exception:
                        pass
                    filepath = save_article(article_data, retry_comments, output_dir)
                    job["results"].append({"title": article_data.get("title"), "file": filepath})
                    log(f"  ✓ 重试成功: {os.path.basename(filepath)}")
                except Exception as retry_e:
                    log(f"  ✗ 重试失败，跳过: {retry_e}")
            except Exception as e:
                log(f"  ✗ 处理失败，跳过: {str(e)[:100]}")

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


@app.route("/api/progress/<job_id>")
def progress_stream(job_id: str):
    """SSE endpoint for real-time batch progress."""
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

            for msg in new_messages:
                payload = json.dumps({"type": "log", "message": msg, "percent": current_percent}, ensure_ascii=False)
                yield f"data: {payload}\n\n"
            sent_count += len(new_messages)

            if current_status == "done":
                payload = json.dumps({"results": current_results, "percent": 100}, ensure_ascii=False)
                yield f"event: done\ndata: {payload}\n\n"
                return

            if current_status == "error":
                payload = json.dumps({"message": current_error or "未知错误"}, ensure_ascii=False)
                yield f"event: error\ndata: {payload}\n\n"
                return

            time.sleep(0.5)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        }
    )


@app.route("/api/open-folder")
def open_folder():
    """Open the output folder in macOS Finder."""
    os.makedirs(OUTPUT_BASE, exist_ok=True)
    result = subprocess.run(["open", OUTPUT_BASE], capture_output=True)
    if result.returncode != 0:
        return jsonify({"success": False, "message": "无法打开文件夹"})
    return jsonify({"success": True})


def _safe_dirname(name: str) -> str:
    """Convert account name to a safe directory name."""
    safe = re.sub(r'[/\\:*?"<>|]', '', name)
    safe = safe.strip() or "未知公众号"
    safe = os.path.basename(safe)  # prevent ../ traversal
    return safe
