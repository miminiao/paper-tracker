import json
import os
import time
import uuid
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from . import analyzer, arxiv_client, db, news, news_analyzer


WECOM_MARKDOWN_MAX_BYTES = 3800


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_cursor(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _local_date(dt: datetime | None = None) -> str:
    timezone_name = os.getenv("APP_TIMEZONE", "Asia/Shanghai")
    zone = ZoneInfo(timezone_name)
    return (dt or _utc_now()).astimezone(zone).date().isoformat()


def daily_fetch_days() -> int:
    raw = os.getenv("DAILY_FETCH_DAYS", "7").strip() or "7"
    value = int(raw)
    if value < 1 or value > 365:
        raise ValueError("DAILY_FETCH_DAYS must be between 1 and 365")
    return value


def _min_score() -> int:
    raw = os.getenv("MIN_RELEVANCE_SCORE", "5").strip() or "5"
    value = int(raw)
    if value < 0 or value > 10:
        raise ValueError("MIN_RELEVANCE_SCORE must be between 0 and 10")
    return value


def _format_paper(item: dict[str, Any], number: int) -> str:
    authors = ", ".join(item.get("authors", [])[:5]) or "作者未提供"
    resources = []
    for label, key in (("开源代码", "code_resources"), ("数据集", "dataset_resources")):
        links = [
            str(resource.get("url") or "").strip()
            for resource in item.get(key) or []
            if isinstance(resource, dict) and str(resource.get("url") or "").startswith(("http://", "https://"))
        ]
        if links:
            resources.append(f"{label}：{', '.join(links[:3])}")
    return "\n".join([
        f"## {number}. [{item.get('priority','P2')}] {item.get('title','')}",
        f"**评分：** {item.get('score',0)}/10 ｜ **提交日期：** {item.get('published','')[:10]}",
        f"**作者：** {authors}",
        f"**论文：** {item.get('url','')} ｜ **PDF：** {item.get('pdf_url','')}",
        f"**摘要：** {item.get('abstract','')}",
        f"**核心内容：** {item.get('one_line_summary','')}",
        f"**技术贡献：** {item.get('technical_contribution','')}",
        f"**CAD 产品启示：** {item.get('cad_product_implication','')}",
        f"**推送原因：** {item.get('reason','')}",
        f"**建议跟进：** {item.get('follow_up','')}",
        *resources,
    ])


def _news_brief_text(digest: dict[str, Any], markdown: bool) -> str:
    lines: list[str] = []
    overview = str(digest.get("overview") or "").strip()
    if overview:
        lines.extend(["资讯概览", overview])
    clusters = digest.get("clusters") if isinstance(digest.get("clusters"), list) else []
    if clusters:
        lines.append("重点主题")
        for cluster in clusters[:5]:
            if not isinstance(cluster, dict):
                continue
            label = str(cluster.get("label") or "相关动态")
            category = str(cluster.get("category") or "其他")
            summary = str(cluster.get("summary") or "")
            lines.append(f"- {label}（{category}，重要性 {cluster.get('importance', 3)}/5）：{summary}")
            articles = cluster.get("articles") if isinstance(cluster.get("articles"), list) else []
            for article in articles[:2]:
                if not isinstance(article, dict):
                    continue
                title = _clip_utf8(article.get("title") or "原文", 100)
                url = str(article.get("url") or "").strip()
                if url.startswith(("https://", "http://")):
                    lines.append(f"  - [{title}]({url})" if markdown else f"  - {title}：{url}")
    signals = digest.get("signals") if isinstance(digest.get("signals"), list) else []
    if signals:
        lines.append("重点信号")
        for signal in signals[:4]:
            if not isinstance(signal, dict):
                continue
            lines.append(f"- {signal.get('title', '值得关注')}：{signal.get('summary', '')}")
            articles = signal.get("articles") if isinstance(signal.get("articles"), list) else []
            if articles:
                article = articles[0]
                url = str(article.get("url") or "").strip()
                title = _clip_utf8(article.get("title") or "证据原文", 90)
                if url.startswith(("https://", "http://")):
                    lines.append(f"  - [{title}]({url})" if markdown else f"  - {title}：{url}")
    watch_items = digest.get("watch_items") if isinstance(digest.get("watch_items"), list) else []
    if watch_items:
        lines.append("后续观察")
        lines.extend(f"- {item}" for item in watch_items[:4])
    implications = digest.get("cad_implications") if isinstance(digest.get("cad_implications"), list) else []
    if implications:
        lines.append("对 CAD / 工业软件的启示")
        lines.extend(f"- {item}" for item in implications[:4])
    articles = digest.get("articles") if isinstance(digest.get("articles"), list) else []
    if articles:
        lines.append("资讯原文")
        for article in articles[:6]:
            if not isinstance(article, dict):
                continue
            title = _clip_utf8(article.get("title") or "资讯原文", 100)
            url = str(article.get("url") or "").strip()
            if url.startswith(("https://", "http://")):
                lines.append(f"- [{title}]({url})" if markdown else f"- {title}：{url}")
    return "\n".join(lines).strip()


def _make_delivery_payload(
    items: list[dict[str, Any]], period: str, news_digest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    digest = news_digest if isinstance(news_digest, dict) else {}
    news_count = max(0, int(digest.get("article_count") or 0))
    if news_count == 0:
        article_ids = set()
        for collection in ("clusters", "signals"):
            for value in digest.get(collection) or []:
                if isinstance(value, dict):
                    article_ids.update(value.get("article_ids") or [])
        news_count = len(article_ids)
    payload = {
        "title": f"CAD + AI 综合研究简报 | {period}",
        "count": len(items) + news_count,
        "paper_count": len(items),
        "news_count": news_count,
        "papers": [{
            "arxiv_id": item["arxiv_id"],
            "title": item["title"],
            "published": item.get("published", ""),
            "abstract": item["abstract"],
            "url": item["url"],
            "pdf_url": item["pdf_url"],
            "score": item["score"],
            "priority": item["priority"],
            "reason": item["reason"],
            "summary": item["one_line_summary"],
            "code_status": item.get("code_status", "not_checked"),
            "code_resources": item.get("code_resources", []),
            "dataset_status": item.get("dataset_status", "not_checked"),
            "dataset_resources": item.get("dataset_resources", []),
        } for item in items],
        "news_digest": digest,
    }
    payload["text"] = _digest_text(payload, markdown=False)
    return payload

def _public_base_url() -> str:
    value = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").strip().rstrip("/")
    if not value:
        value = "http://localhost:8000"
    if not value.startswith(("https://", "http://")):
        raise RuntimeError("PUBLIC_BASE_URL must start with https:// or http://")
    return value


def _clip_utf8(value: Any, max_bytes: int) -> str:
    text = " ".join(str(value or "").split())
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    suffix = "…"
    budget = max(0, max_bytes - len(suffix.encode("utf-8")))
    result: list[str] = []
    used = 0
    for char in text:
        size = len(char.encode("utf-8"))
        if used + size > budget:
            break
        result.append(char)
        used += size
    return "".join(result) + suffix


def _digest_text(payload: dict[str, Any], markdown: bool, max_bytes: int | None = None) -> str:
    base_url = _public_base_url()
    library_url = f"{base_url}/library"
    papers = payload.get("papers") or []
    news_digest = payload.get("news_digest") or {}
    news_count = int(payload.get("news_count") or news_digest.get("article_count") or 0)
    paper_count = len(papers)
    period = str(payload.get("title") or "").rsplit("|", 1)[-1].strip()
    heading = f"CAD + AI 综合研究简报 | {period}"
    header = f"{heading}\n本期包含 {paper_count} 篇论文、{news_count} 条资讯。"
    parts = [header]

    news_text = _news_brief_text(news_digest, markdown)
    if news_text:
        if max_bytes is not None:
            news_budget = min(1800, max(700, max_bytes // 2))
            news_text = _clip_utf8(news_text, news_budget)
        parts.extend(["\n一、资讯动态\n" if not markdown else "\n## 一、资讯动态\n", news_text])

    if papers:
        parts.append("\n二、论文研究\n" if not markdown else "\n## 二、论文研究\n")
    else:
        parts.append("\n本期没有新增达到推送阈值的论文。")

    blocks: list[str] = []
    for index, item in enumerate(papers, 1):
        arxiv_id = str(item.get("arxiv_id") or "").strip()
        detail_url = f"{base_url}/library/papers/{quote(arxiv_id, safe='')}"
        title = _clip_utf8(item.get("title") or arxiv_id, 220)
        summary = _clip_utf8(item.get("summary") or "", 240)
        reason = _clip_utf8(item.get("reason") or "", 130)
        score = item.get("score", "—")
        priority = item.get("priority", "")
        published = str(item.get("published") or "")[:10]
        resource_links = []
        for status_key, key, label in (
            ("code_status", "code_resources", "开源代码"),
            ("dataset_status", "dataset_resources", "数据集"),
        ):
            resources = [
                resource for resource in (item.get(key) or [])
                if isinstance(resource, dict)
            ]
            urls = [
                str(resource.get("url") or "").strip()
                for resource in resources
                if str(resource.get("url") or "").startswith(("https://", "http://"))
            ]
            names = [
                str(resource.get("name") or "").strip()
                for resource in resources
                if str(resource.get("name") or "").strip()
            ]
            if urls:
                resource_links.append(f"{label}链接：" + ", ".join(urls[:2]))
            elif names:
                resource_links.append(f"{label}线索（未提供链接）：" + "、".join(names[:3]))
            elif item.get(status_key) == "not_mentioned":
                resource_links.append(f"{label}：论文元信息未提及")
        if markdown:
            block_lines = [f"**{index}. [{title}]({detail_url})**", f"评分 {score}/10 · {priority} · {published}"]
            if summary:
                block_lines.append(f"> {summary}")
            if reason:
                block_lines.append(f"> 推送原因：{reason}")
            block_lines.extend(resource_links)
        else:
            block_lines = [f"{index}. {title}", f"评分 {score}/10 · {priority} · {published}", f"详情：{detail_url}"]
            if summary:
                block_lines.append(f"摘要：{summary}")
            if reason:
                block_lines.append(f"推送原因：{reason}")
            block_lines.extend(resource_links)
        candidate = "\n\n".join([*parts, *blocks, "\n".join(block_lines)])
        footer_preview = f"\n\n完整论文库：{library_url}"
        if max_bytes is not None and len((candidate + footer_preview).encode("utf-8")) > max_bytes:
            break
        blocks.append("\n".join(block_lines))

    if blocks:
        parts.append("\n\n".join(blocks))
    included = len(blocks)
    omitted = paper_count - included
    footer = (
        f"\n\n另有 {omitted} 篇论文，请打开论文库查看：{library_url}"
        if omitted else f"\n\n完整论文库：{library_url}"
    )
    result = "\n".join(part for part in parts if part) + footer
    if max_bytes is not None and len(result.encode("utf-8")) > max_bytes:
        # Retain the mixed news/paper context plus a usable paper-library link.
        budget = max(0, max_bytes - len(footer.encode("utf-8")))
        result = _clip_utf8("\n".join(part for part in parts if part), budget) + footer
    if max_bytes is not None and len(result.encode("utf-8")) > max_bytes:
        raise RuntimeError("Generated webhook message exceeds its configured byte limit")
    return result

def _check_application_response(result: Any, fmt: str) -> None:
    if not isinstance(result, dict):
        raise RuntimeError("Webhook returned an invalid application response: " + repr(result)[:1000])

    if fmt == "wecom":
        code = result.get("errcode")
        if code is None or str(code) != "0":
            raise RuntimeError("Webhook returned an application error: " + json.dumps(result, ensure_ascii=False))
        return

    if fmt in {"feishu", "welink"}:
        code = result.get("code")
        if code is None or str(code) != "0":
            raise RuntimeError("Webhook returned an application error: " + json.dumps(result, ensure_ascii=False))
        return

    # Generic has no universal response schema. Still inspect common application-level
    # fields so a 2xx response such as WeCom's {"errcode":40058} is not marked as sent.
    if "errcode" in result and str(result["errcode"]) != "0":
        raise RuntimeError("Webhook returned an application error: " + json.dumps(result, ensure_ascii=False))
    if "code" in result and str(result["code"]) not in {"0", "200"}:
        raise RuntimeError("Webhook returned an application error: " + json.dumps(result, ensure_ascii=False))
    if result.get("success") is False or str(result.get("status", "")).lower() in {"error", "failed", "failure"}:
        raise RuntimeError("Webhook returned an application error: " + json.dumps(result, ensure_ascii=False))


def _response_result(response: Any, fmt: str) -> None:
    status_code = getattr(response, "status_code", 200)
    try:
        result = response.json()
    except (ValueError, AttributeError):
        if fmt in {"feishu", "wecom", "welink"}:
            body = str(getattr(response, "text", ""))[:1000]
            raise RuntimeError(
                f"{fmt} webhook returned a non-JSON response (HTTP {status_code}); "
                "application success cannot be verified: " + body
            )
        if status_code >= 400:
            body = str(getattr(response, "text", ""))[:1000]
            raise RuntimeError(f"Webhook returned HTTP {status_code}: {body}")
        # Generic webhooks do not share a response schema; HTTP 2xx is the fallback.
        return

    _check_application_response(result, fmt)
    if status_code >= 400:
        raise RuntimeError(
            f"Webhook returned HTTP {status_code}: "
            + json.dumps(result, ensure_ascii=False)
        )


def send_webhook(delivery: dict[str, Any], webhook: dict[str, Any]) -> None:
    url = str(webhook.get("webhook_url") or webhook.get("url") or "").strip()
    if not url:
        raise RuntimeError("Webhook URL is not configured")
    payload = delivery["payload"]
    fmt = str(webhook.get("webhook_format") or webhook.get("format") or "generic").strip().lower()
    allowed_formats = {"generic", "feishu", "wecom", "welink"}
    if fmt not in allowed_formats:
        raise ValueError("Webhook format must be generic, feishu, wecom, or welink")

    import requests

    if fmt == "wecom":
        message = _digest_text(payload, markdown=True, max_bytes=WECOM_MARKDOWN_MAX_BYTES)
        body = {"msgtype": "markdown", "markdown": {"content": message}}
    elif fmt == "feishu":
        message = _digest_text(payload, markdown=False, max_bytes=18 * 1024)
        body = {"msg_type": "text", "content": {"text": message}}
    elif fmt == "welink":
        message = _digest_text(payload, markdown=False)
        body = {
            "messageType": "text",
            "content": {"text": message},
            "timeStamp": int(time.time() * 1000),
            "uuid": uuid.uuid4().hex,
        }
    else:
        message = _digest_text(payload, markdown=False)
        base_url = _public_base_url()
        body = {
            "title": payload.get("title", "CAD + AI 每日研究情报"),
            "text": message,
            "count": payload.get("count", len(payload.get("papers") or [])),
            "paper_count": payload.get("paper_count", len(payload.get("papers") or [])),
            "news_count": payload.get("news_count", 0),
            "news_digest": payload.get("news_digest") or {},
            "papers": [{
                "arxiv_id": item.get("arxiv_id"),
                "title": item.get("title"),
                "score": item.get("score"),
                "priority": item.get("priority"),
                "reason": item.get("reason"),
                "summary": item.get("summary"),
                "code_status": item.get("code_status", "not_checked"),
                "code_resources": item.get("code_resources") or [],
                "dataset_status": item.get("dataset_status", "not_checked"),
                "dataset_resources": item.get("dataset_resources") or [],
                "detail_url": f"{base_url}/library/papers/{quote(str(item.get('arxiv_id') or ''), safe='')}",
                "url": item.get("url"),
                "pdf_url": item.get("pdf_url"),
            } for item in payload.get("papers") or []],
        }

    response = requests.post(
        url,
        json=body,
        headers={"Idempotency-Key": f"{delivery['period_key']}:{delivery.get('webhook_id', webhook.get('id', 'target'))}"},
        timeout=30,
    )
    _response_result(response, fmt)


def run_manual_collect_analyze_job(job: dict[str, Any]) -> str:
    """Run the same paper + news briefing pipeline used by scheduled daily analysis."""
    return run_daily_briefing_job(job, source="manual")


def run_manual_push_job(job: dict[str, Any]) -> str:
    """Immediately drain due outbox targets, optionally for one selected webhook."""
    payload = job.get("payload") or {}
    webhook_id = payload.get("webhook_id")
    if webhook_id is not None:
        webhook = db.get_webhook(int(webhook_id))
        if not webhook:
            return "该 Webhook 已删除，未执行推送。"
        if not webhook["enabled"]:
            return f"Webhook「{webhook['name']}」当前未启用，未执行推送。"
    else:
        enabled = [item for item in db.list_webhooks() if item["enabled"]]
        if not enabled:
            return "尚未配置已启用的 Webhook，请先在管理界面添加并启用推送目标。"

    db.expedite_pending_webhook_deliveries(
        int(webhook_id) if webhook_id is not None else None
    )
    sent = 0
    failed = 0
    for _ in range(500):
        result = deliver_one(force=True, webhook_id=int(webhook_id) if webhook_id is not None else None)
        if result is None:
            break
        if result == "sent":
            sent += 1
        else:
            failed += 1
    name = f"（目标 Webhook #{int(webhook_id)}）" if webhook_id is not None else "（全部已启用目标）"
    return f"立即推送完成{name}：成功 {sent} 条，失败 {failed} 条；失败目标会按重试策略自动重试。"


def run_analysis_job(job: dict[str, Any]) -> str:
    """Run historical paper backfill or the unified daily research briefing."""
    if job["kind"] != "backfill":
        return run_daily_briefing_job(job, source="daily")

    payload = job.get("payload", {})
    start_day = date.fromisoformat(payload["start_date"])
    end_day = date.fromisoformat(payload["end_date"])
    start = datetime.combine(start_day, dt_time.min, tzinfo=timezone.utc)
    end = datetime.combine(end_day, dt_time(23, 59), tzinfo=timezone.utc)
    job_id = int(job["id"])
    db.update_job_progress(job_id, 0, 0, f"历史检索区间：{start.isoformat()[:10]} 至 {end.isoformat()[:10]}")

    def search_progress(current: int, total: int, message: str) -> None:
        db.update_job_progress(job_id, current, total, message)

    fetched = arxiv_client.fetch_range(start, end, progress=search_progress)
    db.upsert_papers(fetched)
    unanalyzed = db.get_unanalyzed_papers([paper["arxiv_id"] for paper in fetched])
    batch_size = max(1, min(10, int(os.getenv("LLM_BATCH_SIZE", "4").strip() or "4")))
    analyzed_count = 0
    for offset in range(0, len(unanalyzed), batch_size):
        batch = unanalyzed[offset:offset + batch_size]
        results, actual_model = analyzer.analyze_batch(batch)
        for item in results:
            db.save_analysis(item["arxiv_id"], item, actual_model, "backfill")
            analyzed_count += 1
        completed = min(offset + len(batch), len(unanalyzed))
        db.update_job_progress(job_id, completed, len(unanalyzed), f"历史论文分析中：已完成 {completed}/{len(unanalyzed)} 篇")
    return f"历史补跑完成：检索 {len(fetched)} 篇，新增分析 {analyzed_count} 篇。该任务只入库，不创建推送。"


def run_daily_briefing_job(job: dict[str, Any], source: str = "daily") -> str:
    """Collect and analyze papers + news, then enqueue one combined daily brief."""
    job_id = int(job["id"])
    end = _utc_now()
    if source == "daily":
        cursor_before = db.get_setting("analysis_cursor", "").strip() or None
        start = (
            _parse_cursor(cursor_before) - timedelta(days=daily_fetch_days())
            if cursor_before else end - timedelta(days=daily_fetch_days())
        )
        analysis_since = cursor_before
        analysis_source = "daily"
    else:
        start = end - timedelta(days=daily_fetch_days())
        analysis_since = str(job.get("created_at") or "")
        analysis_source = "manual"

    db.update_job_progress(job_id, 0, 0, f"论文采集区间：{start.isoformat()[:10]} 至 {end.isoformat()[:10]}")

    def search_progress(current: int, total: int, message: str) -> None:
        db.update_job_progress(job_id, current, total, "论文采集：" + message)

    fetched = arxiv_client.fetch_range(start, end, progress=search_progress)
    db.upsert_papers(fetched)
    paper_ids = [paper["arxiv_id"] for paper in fetched]
    unanalyzed = db.get_unanalyzed_papers(paper_ids)
    total = len(unanalyzed)
    batch_size = max(1, min(10, int(os.getenv("LLM_BATCH_SIZE", "4").strip() or "4")))
    analyzed_count = 0
    for offset in range(0, total, batch_size):
        batch = unanalyzed[offset:offset + batch_size]
        results, actual_model = analyzer.analyze_batch(batch)
        for item in results:
            db.save_analysis(item["arxiv_id"], item, actual_model, analysis_source)
            analyzed_count += 1
        completed = min(offset + len(batch), total)
        db.update_job_progress(
            job_id, completed, total,
            f"论文分析：已完成 {completed}/{total} 篇；资源线索与评分同步完成",
        )

    # News collection and semantic clustering are part of the same daily run.
    news_message = news.fetch_and_store(job)
    period = _local_date(end)
    digest_message = news_analyzer.generate_daily_digest(period)
    digest = db.get_news_digest(period) or {}
    qualified = db.get_qualified_analyses(
        paper_ids,
        min_score=_min_score(),
        analyzed_since=analysis_since,
        analysis_source=analysis_source,
    )
    news_count = max(0, int(digest.get("article_count") or 0))
    has_news_digest = bool(news_count or digest.get("clusters") or digest.get("signals"))
    delivery_id = None
    if qualified or has_news_digest:
        payload = _make_delivery_payload(qualified, period, digest)
        period_key = (
            f"daily:{period}" if source == "daily"
            else f"manual:{period}:job-{job_id}"
        )
        delivery_id = db.create_delivery(
            period_key=period_key,
            payload=payload,
            arxiv_ids=[item["arxiv_id"] for item in qualified],
        )

    if source == "daily":
        db.set_analysis_cursor(end.isoformat())

    return (
        f"{'每日' if source == 'daily' else '立即'}综合分析完成："
        f"论文检索 {len(fetched)} 篇，新分析 {analyzed_count} 篇，"
        f"达到推送阈值 {len(qualified)} 篇；资讯摘要覆盖 {news_count} 条。"
        f"{'已创建综合推送记录 #' + str(delivery_id) + '。' if delivery_id else '本次没有需要推送的内容。'}"
        f"\n{news_message}\n{digest_message}"
    )

def deliver_one(force: bool = False, webhook_id: int | None = None) -> str | None:
    """Send one independently tracked delivery target; return sent, failed, or None."""
    if not force and not db.get_settings()["daily_push_enabled"]:
        return None
    target = db.claim_delivery_target(webhook_id=webhook_id)
    if not target:
        return None
    try:
        send_webhook(target, target)
        db.mark_delivery_target_sent(int(target["target_id"]))
        return "sent"
    except Exception as exc:
        error = str(exc)
        secret_url = str(target.get("webhook_url") or target.get("url") or "").strip()
        if secret_url:
            error = error.replace(secret_url, "[REDACTED WEBHOOK URL]")
        db.mark_delivery_target_failed(
            int(target["target_id"]), int(target["attempts"]), error,
        )
        print(
            f"Webhook delivery {target['target_id']} ({target.get('name', 'unknown')}) failed; retry scheduled: {error}",
            flush=True,
        )
        return "failed"
