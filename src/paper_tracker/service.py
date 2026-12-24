import json
import os
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from . import analyzer, arxiv_client, db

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
            "abstract": item["abstract"],
            "url": item["url"],
            "pdf_url": item["pdf_url"],
            "score": item["score"],
            "priority": item["priority"],
            "reason": item["reason"],
            "summary": item["one_line_summary"],
        } for item in items],
    }

def run_analysis_job(job: dict[str, Any]) -> str:
    kind = job["kind"]
    payload = job.get("payload", {})
    source = "backfill" if kind == "backfill" else "daily"

    if kind == "backfill":
        start_day = date.fromisoformat(payload["start_date"])
        end_day = date.fromisoformat(payload["end_date"])
        start = datetime.combine(start_day, time.min, tzinfo=timezone.utc)
        end = datetime.combine(end_day, time(23, 59), tzinfo=timezone.utc)
        cursor_before = None
    else:
        cursor_before = db.get_setting("analysis_cursor", "").strip() or None
        end = _utc_now()
        if cursor_before:
            # Re-query a small overlap to catch delayed index visibility; existing analyses are skipped.
            start = _parse_cursor(cursor_before) - timedelta(days=2)
        else:
            start = end - timedelta(days=2)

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
    model_name = os.getenv("OPENAI_API_MODEL", "").strip()
    for offset in range(0, len(unanalyzed), batch_size):
        batch = unanalyzed[offset:offset + batch_size]
        results, actual_model = analyzer.analyze_batch(batch)
        model_name = actual_model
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

def send_webhook(delivery: dict[str, Any]) -> None:
    url = os.getenv("WEBHOOK_URL", "").strip()
    if not url:
        raise RuntimeError("WEBHOOK_URL is not configured")
    payload = delivery["payload"]
    fmt = os.getenv("WEBHOOK_FORMAT", "generic").strip().lower() or "generic"
    if fmt == "slack":
        body = {"text": payload["text"][:12000]}
    elif fmt == "feishu":
        body = {"msg_type": "text", "content": {"text": payload["text"][:12000]}}
    elif fmt == "wecom":
        body = {"msgtype": "markdown", "markdown": {"content": payload["text"][:3800]}}
    elif fmt == "generic":
        body = payload
    else:
        raise ValueError("WEBHOOK_FORMAT must be generic, feishu, wecom, or slack")

    import requests
    response = requests.post(
        url,
        json=body,
        headers={"Idempotency-Key": str(delivery["period_key"])},
        timeout=30,
    )
    response.raise_for_status()
    if fmt in {"feishu", "wecom"}:
        try:
            result = response.json()
        except ValueError:
            result = {}
        code = result.get("code") if fmt == "feishu" else result.get("errcode")
        if code not in (None, 0):
            raise RuntimeError("Webhook returned an application error: " + json.dumps(result, ensure_ascii=False))

def deliver_one() -> bool:
    if not db.get_settings()["daily_push_enabled"]:
        return False
    delivery = db.claim_delivery()
    if not delivery:
        return False
    try:
        send_webhook(delivery)
        db.mark_delivery_sent(int(delivery["id"]))
        return True
    except Exception as exc:
        error = str(exc)
        for secret_name in ("WEBHOOK_URL", "OPENAI_API_KEY"):
            secret_value = os.getenv(secret_name, "").strip()
            if secret_value:
                error = error.replace(secret_value, "[REDACTED]")
        db.mark_delivery_failed(int(delivery["id"]), int(delivery["attempts"]), error)
        print(f"Delivery {delivery['id']} failed; retry scheduled: {error}", flush=True)
        return False
