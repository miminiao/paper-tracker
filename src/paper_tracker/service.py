import json
import os
import time
import uuid
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from . import analyzer, arxiv_client, db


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
    ])


def _make_delivery_payload(items: list[dict[str, Any]], period: str) -> dict[str, Any]:
    lines = [
        f"# CAD + AI 每日研究情报 | {period}",
        f"本次有 {len(items)} 篇新完成分析且达到推送阈值的论文。",
        "> 分析依据 arXiv 标题和摘要，不等同于阅读全文；工程成熟度与实验细节需进一步核验。",
        "",
    ]
    for i, item in enumerate(items, 1):
        lines.extend([_format_paper(item, i), ""])
    return {
        "title": f"CAD + AI 每日研究情报 | {period}",
        "text": "\n".join(lines),
        "count": len(items),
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
        } for item in items],
    }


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
    period = str(payload.get("title") or "").rsplit("|", 1)[-1].strip()
    header = (
        f"# CAD + AI 每日研究情报 | {period}\n本次有 {len(papers)} 篇新完成分析且达到推送阈值的论文。"
        if markdown else
        f"CAD + AI 每日研究情报 | {period}\n本次有 {len(papers)} 篇新完成分析且达到推送阈值的论文。"
    )

    blocks: list[str] = []
    included = 0
    for index, item in enumerate(papers, 1):
        arxiv_id = str(item.get("arxiv_id") or "").strip()
        detail_url = f"{base_url}/library/papers/{quote(arxiv_id, safe='')}"
        title = _clip_utf8(item.get("title") or arxiv_id, 220)
        summary = _clip_utf8(item.get("summary") or "", 280)
        reason = _clip_utf8(item.get("reason") or "", 160)
        score = item.get("score", "—")
        priority = item.get("priority", "")
        published = str(item.get("published") or "")[:10]
        if markdown:
            heading = f"**{index}. [{title}]({detail_url})**"
            metadata = f"评分 {score}/10 · {priority} · {published}"
            parts = [heading, metadata]
            if summary:
                parts.append(f"> {summary}")
            if reason:
                parts.append(f"> 推送原因：{reason}")
        else:
            heading = f"{index}. {title}"
            metadata = f"评分 {score}/10 · {priority} · {published}"
            parts = [heading, metadata, f"详情：{detail_url}"]
            if summary:
                parts.append(f"摘要：{summary}")
            if reason:
                parts.append(f"推送原因：{reason}")
        block = "\n".join(parts)
        candidate_blocks = [*blocks, block]
        omitted = len(papers) - len(candidate_blocks)
        suffix = (
            f"\n\n另有 {omitted} 篇，请打开论文库查看：{library_url}"
            if omitted else f"\n\n完整论文库：{library_url}"
        )
        candidate = header + "\n\n" + "\n\n".join(candidate_blocks) + suffix
        if max_bytes is not None and len(candidate.encode("utf-8")) > max_bytes:
            break
        blocks.append(block)
        included = len(blocks)

    omitted = len(papers) - included
    if omitted:
        footer = f"\n\n另有 {omitted} 篇，请打开论文库查看：{library_url}"
    else:
        footer = f"\n\n完整论文库：{library_url}"
    result = header + ("\n\n" + "\n\n".join(blocks) if blocks else "") + footer
    if max_bytes is not None and len(result.encode("utf-8")) > max_bytes:
        # Header and library link are deliberately kept; this is only a last-resort guard.
        result = _clip_utf8(header, max_bytes - len(footer.encode("utf-8"))) + footer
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
            "papers": [{
                "arxiv_id": item.get("arxiv_id"),
                "title": item.get("title"),
                "score": item.get("score"),
                "priority": item.get("priority"),
                "reason": item.get("reason"),
                "summary": item.get("summary"),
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


def run_fetch_job(job: dict[str, Any]) -> str:
    """Fetch recent CAD+AI papers into SQLite without invoking the LLM."""
    end = _utc_now()
    start = end - timedelta(days=daily_fetch_days())
    job_id = int(job["id"])
    db.update_job_progress(job_id, 0, 0, f"抓取区间：{start.isoformat()[:10]} 至 {end.isoformat()[:10]}")

    def search_progress(current: int, total: int, message: str) -> None:
        db.update_job_progress(job_id, current, total, message)

    fetched = arxiv_client.fetch_range(start, end, progress=search_progress)
    db.upsert_papers(fetched)
    return f"立即抓取完成：检索到 {len(fetched)} 篇候选论文，已更新论文库；本次未调用 AI 分析。"


def run_manual_collect_analyze_job(job: dict[str, Any]) -> str:
    """Fetch recent papers, then analyze all pending papers in the library."""
    fetch_message = run_fetch_job(job)
    analysis_message = run_pending_analysis_job(job)
    return f"{fetch_message}\n{analysis_message}"


def run_resource_check_job(job: dict[str, Any]) -> str:
    """Backfill open-source code/dataset checks without rerunning paper scoring or creating deliveries."""
    job_id = int(job["id"])
    limit_raw = os.getenv("RESOURCE_CHECK_MAX_PAPERS", "500").strip() or "5000"
    batch_raw = os.getenv("RESOURCE_CHECK_BATCH_SIZE", os.getenv("LLM_BATCH_SIZE", "8")).strip() or "8"
    try:
        limit = max(1, min(10000, int(limit_raw)))
        batch_size = max(1, min(20, int(batch_raw)))
    except ValueError as exc:
        raise ValueError("RESOURCE_CHECK_MAX_PAPERS and RESOURCE_CHECK_BATCH_SIZE must be integers") from exc

    pending = db.get_papers_needing_resource_check(limit=limit)
    total = len(pending)
    if not total:
        db.update_job_progress(job_id, 0, 0, "没有需要补查的论文")
        return "历史开源资源补查完成：没有待补查论文。"

    db.update_job_progress(job_id, 0, total, f"发现 {total} 篇需要补查开源资源的论文。正在刷新 arXiv 作者备注…")
    refreshed_comments = 0
    try:
        metadata = arxiv_client.fetch_by_ids([paper["arxiv_id"] for paper in pending])
        comments = {
            paper["arxiv_id"]: paper.get("comment", "")
            for paper in metadata
        }
        refreshed_comments = db.update_paper_comments(comments)
    except Exception as exc:
        # Continue using the metadata already stored; report that comments could not be refreshed.
        print(f"Resource backfill metadata refresh failed; using stored metadata: {str(exc)[:300]}", flush=True)

    pending = db.get_papers_needing_resource_check(limit=limit)
    checked = 0
    for offset in range(0, len(pending), batch_size):
        batch = pending[offset:offset + batch_size]
        results, _model = analyzer.analyze_resource_check_batch(batch)
        for item in results:
            db.save_resource_check(item["arxiv_id"], item)
        checked += len(results)
        db.update_job_progress(
            job_id,
            checked,
            len(pending),
            f"历史资源补查中：已完成 {checked}/{len(pending)} 篇",
        )

    return (
        f"历史开源资源补查完成：更新 {checked} 篇论文，"
        f"刷新到 {refreshed_comments} 条作者备注；只更新代码/数据集字段，未修改论文评分，也未创建推送。"
    )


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


def run_pending_analysis_job(job: dict[str, Any]) -> str:
    """Analyze all stored, not-yet-analyzed papers; qualified results enter the outbox."""
    job_id = int(job["id"])
    pending = db.get_all_unanalyzed_papers()
    total = len(pending)
    if not pending:
        db.update_job_progress(job_id, 0, 0, "论文库中没有待分析论文")
        return "立即分析完成：论文库中没有待分析论文。"

    db.update_job_progress(job_id, 0, total, f"发现 {total} 篇待分析论文")
    batch_size_raw = os.getenv("LLM_BATCH_SIZE", "4").strip() or "4"
    batch_size = max(1, min(10, int(batch_size_raw)))
    analyzed_ids: list[str] = []
    for offset in range(0, total, batch_size):
        batch = pending[offset:offset + batch_size]
        results, actual_model = analyzer.analyze_batch(batch)
        for item in results:
            db.save_analysis(item["arxiv_id"], item, actual_model, "manual")
            analyzed_ids.append(item["arxiv_id"])
        completed = min(offset + len(batch), total)
        db.update_job_progress(
            job_id, completed, total,
            f"立即分析中：已完成 {completed}/{total} 篇",
        )

    qualified = db.get_qualified_analyses(
        analyzed_ids,
        min_score=_min_score(),
        analysis_source="manual",
    )
    if qualified:
        period = _local_date()
        payload = _make_delivery_payload(qualified, period)
        db.create_delivery(
            period_key=f"manual:{period}:job-{job_id}",
            payload=payload,
            arxiv_ids=[item["arxiv_id"] for item in qualified],
        )

    return (
        f"立即分析完成：分析 {len(analyzed_ids)} 篇，"
        f"其中 {len(qualified)} 篇达到推送阈值并已加入推送队列。"
        "实际发送仍受每日自动推送开关控制。"
    )


def run_analysis_job(job: dict[str, Any]) -> str:
    kind = job["kind"]
    payload = job.get("payload", {})
    source = "backfill" if kind == "backfill" else "daily"

    if kind == "backfill":
        start_day = date.fromisoformat(payload["start_date"])
        end_day = date.fromisoformat(payload["end_date"])
        start = datetime.combine(start_day, dt_time.min, tzinfo=timezone.utc)
        end = datetime.combine(end_day, dt_time(23, 59), tzinfo=timezone.utc)
        cursor_before = None
    else:
        cursor_before = db.get_setting("analysis_cursor", "").strip() or None
        end = _utc_now()
        if cursor_before:
            start = _parse_cursor(cursor_before) - timedelta(days=daily_fetch_days())
        else:
            start = end - timedelta(days=daily_fetch_days())

    start_label = start.isoformat()
    end_label = end.isoformat()
    job_id = int(job["id"])
    db.update_job_progress(job_id, 0, 0, f"检索区间：{start_label[:10]} 至 {end_label[:10]}")

    def search_progress(current: int, total: int, message: str) -> None:
        db.update_job_progress(job_id, current, total, message)

    fetched = arxiv_client.fetch_range(start, end, progress=search_progress)
    db.upsert_papers(fetched)
    paper_ids = [paper["arxiv_id"] for paper in fetched]
    unanalyzed = db.get_unanalyzed_papers(paper_ids)
    db.update_job_progress(job_id, 0, len(unanalyzed), f"检索到 {len(fetched)} 篇候选，待分析 {len(unanalyzed)} 篇")

    batch_size_raw = os.getenv("LLM_BATCH_SIZE", "4").strip() or "4"
    batch_size = max(1, min(10, int(batch_size_raw)))
    analyzed_count = 0
    for offset in range(0, len(unanalyzed), batch_size):
        batch = unanalyzed[offset:offset + batch_size]
        results, actual_model = analyzer.analyze_batch(batch)
        for item in results:
            db.save_analysis(item["arxiv_id"], item, actual_model, source)
            analyzed_count += 1
        db.update_job_progress(
            job_id,
            min(offset + len(batch), len(unanalyzed)),
            len(unanalyzed),
            f"AI 分析中：已完成 {min(offset + len(batch), len(unanalyzed))}/{len(unanalyzed)} 篇",
        )

    if source == "backfill":
        return f"历史补跑完成：检索 {len(fetched)} 篇，新增分析 {analyzed_count} 篇。该任务不会创建或触发推送。"

    qualified = db.get_qualified_analyses(
        paper_ids,
        min_score=_min_score(),
        analyzed_since=cursor_before,
        analysis_source="daily",
    )
    period = _local_date(end)
    if qualified:
        payload = _make_delivery_payload(qualified, period)
        db.create_delivery(
            period_key=f"daily:{period}:job-{job_id}",
            payload=payload,
            arxiv_ids=[item["arxiv_id"] for item in qualified],
        )

    db.set_analysis_cursor(end.isoformat())
    return f"每日分析完成：检索 {len(fetched)} 篇候选，新分析 {analyzed_count} 篇，达到推送阈值 {len(qualified)} 篇。"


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
