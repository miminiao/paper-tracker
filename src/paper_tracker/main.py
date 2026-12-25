import hmac
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import db, news, news_analyzer, service


APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
security = HTTPBasic()
scheduler = BackgroundScheduler()


def require_auth(credentials: HTTPBasicCredentials = Depends(security)) -> str:
    expected_user = os.getenv("APP_USERNAME", "admin")
    expected_password = os.getenv("APP_PASSWORD", "").strip()
    if not expected_password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="APP_PASSWORD is not configured. Set it in the Docker environment.",
        )
    ok_user = hmac.compare_digest(credentials.username, expected_user)
    ok_password = hmac.compare_digest(credentials.password, expected_password)
    if not (ok_user and ok_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


def _timezone() -> ZoneInfo:
    return ZoneInfo(os.getenv("APP_TIMEZONE", "Asia/Shanghai"))


def _daily_key() -> str:
    return "daily-analysis:" + datetime.now(_timezone()).date().isoformat()


def enqueue_daily_analysis() -> int | None:
    if not db.get_settings()["daily_analysis_enabled"]:
        return None
    return db.create_job("daily_analysis", {}, dedupe_key=_daily_key())


def maybe_enqueue_startup_catchup() -> None:
    if not db.get_settings()["daily_analysis_enabled"]:
        return
    cursor = db.get_setting("analysis_cursor", "").strip()
    if not cursor:
        enqueue_daily_analysis()
        return
    parsed = datetime.fromisoformat(cursor)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - parsed.astimezone(timezone.utc) >= timedelta(hours=20):
        enqueue_daily_analysis()


def enqueue_news_refresh() -> int | None:
    enabled = os.getenv("NEWS_ENABLED", "1").strip().lower()
    if enabled in {"0", "false", "no", "off"}:
        return None
    return db.create_job_if_not_active("news_refresh", {})


def enqueue_resource_check() -> int | None:
    return db.create_job_if_not_active("resource_check", {})


def enqueue_news_digest(force: bool = False) -> int | None:
    enabled = os.getenv("NEWS_AI_ENABLED", "1").strip().lower()
    if enabled in {"0", "false", "no", "off"}:
        return None
    date_key = datetime.now(_timezone()).date().isoformat()
    if not force and db.get_news_digest(date_key):
        return None
    return db.create_job_if_not_active("news_digest", {"date_key": date_key})

def enqueue_scheduled_news_digest() -> int | None:
    """Refresh today's digest at the configured daily time, even if startup made an early one."""
    return enqueue_news_digest(force=True)


def process_one_job() -> None:
    job = db.claim_job()
    if not job:
        return
    try:
        if job["kind"] in {"daily_analysis", "backfill"}:
            message = service.run_analysis_job(job)
        elif job["kind"] == "manual_collect_analyze":
            message = service.run_manual_collect_analyze_job(job)
        elif job["kind"] == "manual_fetch":
            message = service.run_fetch_job(job)
        elif job["kind"] == "manual_analysis":
            message = service.run_pending_analysis_job(job)
        elif job["kind"] == "manual_push":
            message = service.run_manual_push_job(job)
        elif job["kind"] == "news_refresh":
            message = news.fetch_and_store(job)
        elif job["kind"] == "resource_check":
            message = service.run_resource_check_job(job)
        elif job["kind"] == "news_digest":
            date_key = str(job.get("payload", {}).get("date_key") or datetime.now(_timezone()).date().isoformat())
            message = news_analyzer.generate_daily_digest(date_key)
        else:
            raise ValueError("Unsupported job kind: " + str(job["kind"]))
        db.finish_job(int(job["id"]), message)
    except Exception as exc:
        error = str(exc)
        for secret_name in ("OPENAI_API_KEY",):
            secret_value = os.getenv(secret_name, "").strip()
            if secret_value:
                error = error.replace(secret_value, "[REDACTED]")
        db.fail_job(int(job["id"]), int(job["attempts"]), error)
        print(f"Job {job['id']} failed; retry scheduled: {error}", flush=True)


def process_outbox() -> None:
    if not db.get_settings()["daily_push_enabled"]:
        return
    for _ in range(5):
        if not service.deliver_one():
            break


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    db.recover_interrupted_work()
    timezone_name = os.getenv("APP_TIMEZONE", "Asia/Shanghai")
    zone = ZoneInfo(timezone_name)
    analysis_hour = int(os.getenv("ANALYSIS_HOUR", "8"))
    analysis_minute = int(os.getenv("ANALYSIS_MINUTE", "0"))
    news_refresh_hours = max(1, min(168, int(os.getenv("NEWS_REFRESH_HOURS", "4"))))
    news_digest_hour = max(0, min(23, int(os.getenv("NEWS_DIGEST_HOUR", "9"))))
    news_digest_minute = max(0, min(59, int(os.getenv("NEWS_DIGEST_MINUTE", "0"))))
    scheduler.add_job(
        process_one_job, "interval", seconds=5, id="job-worker",
        max_instances=1, coalesce=True, replace_existing=True,
    )
    scheduler.add_job(
        process_outbox, "interval", seconds=30, id="outbox-worker",
        max_instances=1, coalesce=True, replace_existing=True,
    )
    scheduler.add_job(
        enqueue_daily_analysis,
        CronTrigger(hour=analysis_hour, minute=analysis_minute, timezone=zone),
        id="daily-analysis-trigger", max_instances=1, coalesce=True, replace_existing=True,
    )
    scheduler.add_job(
        enqueue_news_refresh, "interval", hours=news_refresh_hours,
        id="news-refresh-trigger", max_instances=1, coalesce=True, replace_existing=True,
    )
    scheduler.add_job(
        enqueue_scheduled_news_digest,
        CronTrigger(hour=news_digest_hour, minute=news_digest_minute, timezone=zone),
        id="news-digest-trigger", max_instances=1, coalesce=True, replace_existing=True,
    )
    scheduler.start()
    maybe_enqueue_startup_catchup()
    enqueue_news_refresh()
    enqueue_news_digest()
    try:
        yield
    finally:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title="Paper Tracker", version="2.1.0", lifespan=lifespan,
    docs_url=None, redoc_url=None, openapi_url=None,
)
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
admin = APIRouter(dependencies=[Depends(require_auth)])


class SettingsUpdate(BaseModel):
    daily_analysis_enabled: bool | None = None
    daily_push_enabled: bool | None = None


class BackfillRequest(BaseModel):
    start_date: date
    end_date: date


class WebhookInput(BaseModel):
    name: str
    url: str
    format: str = "generic"
    enabled: bool = True


def _validate_paper_filters(priority: str, start_date: str, end_date: str) -> None:
    allowed_priorities = {"", "P0", "P1", "P2", "不推送", "待分析"}
    if priority not in allowed_priorities:
        raise HTTPException(status_code=400, detail="Invalid priority")
    for value in (start_date, end_date):
        if value:
            try:
                date.fromisoformat(value)
            except ValueError:
                raise HTTPException(status_code=400, detail="Dates must use YYYY-MM-DD")


def _public_paper(item: dict) -> dict:
    public_fields = (
        "arxiv_id", "title", "abstract", "authors", "published", "categories",
        "url", "pdf_url", "score", "priority", "topic_tags", "one_line_summary",
        "technical_contribution", "cad_product_implication", "engineering_readiness",
        "follow_up", "reason", "analyzed_at", "code_status", "code_resources",
        "dataset_status", "dataset_resources", "resource_check_scope",
    )
    return {key: item.get(key) for key in public_fields}


# Public research library: intentionally has no Basic Auth dependency.
@app.get("/library", response_class=HTMLResponse)
async def public_library_page(request: Request):
    return templates.TemplateResponse(request=request, name="public_library.html", context={})


@app.get("/library/papers/{arxiv_id}", response_class=HTMLResponse)
async def public_paper_page(request: Request, arxiv_id: str):
    if not db.get_paper(arxiv_id):
        raise HTTPException(status_code=404, detail="Paper not found")
    return templates.TemplateResponse(
        request=request, name="public_paper.html", context={"arxiv_id": arxiv_id}
    )


@app.get("/api/public/overview")
async def api_public_overview():
    return db.public_overview()


@app.get("/api/public/papers")
async def api_public_papers(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    q: str = Query("", max_length=200),
    priority: str = Query("", max_length=20),
    start_date: str = Query("", max_length=10),
    end_date: str = Query("", max_length=10),
):
    _validate_paper_filters(priority, start_date, end_date)
    data = db.list_papers(page, page_size, q, priority, start_date, end_date)
    data["items"] = [_public_paper(item) for item in data["items"]]
    return data


@app.get("/api/public/papers/{arxiv_id}")
async def api_public_paper_detail(arxiv_id: str):
    item = db.get_paper(arxiv_id)
    if not item:
        raise HTTPException(status_code=404, detail="Paper not found")
    return _public_paper(item)


@app.get("/knowledge-graph", response_class=HTMLResponse)
async def knowledge_graph_page(request: Request):
    return templates.TemplateResponse(request=request, name="knowledge_graph.html", context={})


@app.get("/api/public/knowledge-graph")
async def api_public_knowledge_graph(limit: int = Query(160, ge=1, le=300)):
    return db.get_knowledge_graph(limit)


@app.get("/news", response_class=HTMLResponse)
async def public_news_page(request: Request):
    return templates.TemplateResponse(request=request, name="news.html", context={})


@app.get("/api/public/news/digest")
async def api_public_news_digest():
    return db.get_latest_news_digest() or {}


@app.get("/api/public/news")
async def api_public_news(
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    q: str = Query("", max_length=200),
    category: str = Query("", max_length=40),
):
    return db.list_news(page, page_size, q, category)


@app.get("/healthz")
async def healthz():
    return {"ok": True, "service": "paper-tracker"}


# Admin console: all routes declared on this router require HTTP Basic Auth.
@admin.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="index.html", context={})


@admin.get("/papers/{arxiv_id}", response_class=HTMLResponse)
async def paper_page(request: Request, arxiv_id: str):
    if not db.get_paper(arxiv_id):
        raise HTTPException(status_code=404, detail="Paper not found")
    return templates.TemplateResponse(request=request, name="paper.html", context={"arxiv_id": arxiv_id})


@admin.get("/api/overview")
async def api_overview():
    data = db.overview()
    data["timezone"] = os.getenv("APP_TIMEZONE", "Asia/Shanghai")
    data["analysis_schedule"] = f'{int(os.getenv("ANALYSIS_HOUR", "8")):02d}:{int(os.getenv("ANALYSIS_MINUTE", "0")):02d}'
    return data


@admin.get("/api/settings")
async def api_settings():
    return {
        **db.get_settings(),
        "timezone": os.getenv("APP_TIMEZONE", "Asia/Shanghai"),
        "analysis_schedule": f'{int(os.getenv("ANALYSIS_HOUR", "8")):02d}:{int(os.getenv("ANALYSIS_MINUTE", "0")):02d}',
    }


@admin.put("/api/settings")
async def api_update_settings(payload: SettingsUpdate):
    values = payload.model_dump(exclude_none=True)
    before = db.get_settings()
    after = db.update_settings(values)
    if values.get("daily_analysis_enabled") is True and not before["daily_analysis_enabled"]:
        db.create_job(
            "daily_analysis", {},
            dedupe_key="resume-analysis:" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"),
        )
    return after


@admin.get("/api/webhooks")
async def api_webhooks():
    return {"items": db.list_webhooks()}


@admin.post("/api/webhooks", status_code=201)
async def api_create_webhook(payload: WebhookInput):
    try:
        item = db.save_webhook(
            payload.name, payload.url, payload.format, payload.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if item["enabled"]:
        db.ensure_pending_delivery_targets(int(item["id"]))
    return item


@admin.put("/api/webhooks/{webhook_id}")
async def api_update_webhook(webhook_id: int, payload: WebhookInput):
    try:
        item = db.save_webhook(
            payload.name, payload.url, payload.format, payload.enabled, webhook_id,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="Webhook not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if item["enabled"]:
        db.ensure_pending_delivery_targets(webhook_id)
    return item


@admin.delete("/api/webhooks/{webhook_id}")
async def api_delete_webhook(webhook_id: int):
    if not db.delete_webhook(webhook_id):
        raise HTTPException(status_code=404, detail="Webhook not found")
    return {"deleted": True}


@admin.post("/api/webhooks/{webhook_id}/push", status_code=202)
async def api_push_webhook_now(webhook_id: int):
    webhook = db.get_webhook(webhook_id)
    if not webhook:
        raise HTTPException(status_code=404, detail="Webhook not found")
    if not webhook["enabled"]:
        raise HTTPException(status_code=409, detail="请先启用该 Webhook，再执行立即推送")
    job_id = db.create_job_if_not_active("manual_push", {"webhook_id": webhook_id})
    if job_id is None:
        raise HTTPException(status_code=409, detail="已有立即推送任务正在执行")
    return {
        "job_id": job_id,
        "status": "pending",
        "message": f"已加入仅推送到「{webhook['name']}」的任务。",
    }


@admin.get("/api/webhook-deliveries")
async def api_webhook_deliveries(
    limit: int = Query(40, ge=1, le=200),
    webhook_id: int | None = Query(None, ge=1),
):
    return {"items": db.list_webhook_deliveries(limit, webhook_id)}


@admin.post("/api/webhook-deliveries/{target_id}/retry")
async def api_retry_webhook_delivery(target_id: int):
    if not db.retry_webhook_delivery(target_id):
        raise HTTPException(status_code=409, detail="该推送记录当前不可重试")
    return {"target_id": target_id, "status": "pending"}


@admin.get("/api/papers")
async def api_papers(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    q: str = Query("", max_length=200),
    priority: str = Query("", max_length=20),
    start_date: str = Query("", max_length=10),
    end_date: str = Query("", max_length=10),
):
    _validate_paper_filters(priority, start_date, end_date)
    return db.list_papers(page, page_size, q, priority, start_date, end_date)


@admin.get("/api/papers/{arxiv_id}")
async def api_paper_detail(arxiv_id: str):
    item = db.get_paper(arxiv_id)
    if not item:
        raise HTTPException(status_code=404, detail="Paper not found")
    return item


@admin.post("/api/backfills", status_code=202)
async def api_create_backfill(payload: BackfillRequest):
    if payload.end_date < payload.start_date:
        raise HTTPException(status_code=400, detail="end_date must be on or after start_date")
    if payload.end_date > datetime.now(_timezone()).date():
        raise HTTPException(status_code=400, detail="end_date cannot be in the future")
    if (payload.end_date - payload.start_date).days > 366:
        raise HTTPException(status_code=400, detail="A single backfill is limited to 366 days")
    job_id = db.create_job(
        "backfill",
        {"start_date": payload.start_date.isoformat(), "end_date": payload.end_date.isoformat(), "push": False},
    )
    return {"job_id": job_id, "status": "pending", "message": "已加入历史补跑队列；该任务只分析入库，不会触发推送。"}


@admin.post("/api/actions/collect-analyze", status_code=202)
async def api_trigger_collect_analyze():
    job_id = db.create_job_if_not_active("manual_collect_analyze", {})
    if job_id is None:
        raise HTTPException(status_code=409, detail="立即抓取并分析任务已在队列中或正在运行")
    return {
        "job_id": job_id,
        "status": "pending",
        "message": f"已加入立即抓取并分析队列：先抓取最近 {service.daily_fetch_days()} 天论文，再分析论文库内所有待分析论文；合格结果按每日推送开关处理。",
    }


@admin.post("/api/actions/resource-check", status_code=202)
async def api_trigger_resource_check():
    job_id = enqueue_resource_check()
    if job_id is None:
        raise HTTPException(status_code=409, detail="历史开源资源补查任务已在队列中或正在运行")
    return {
        "job_id": job_id,
        "status": "pending",
        "message": "已加入历史资源补查队列。只更新代码/数据集识别，不重新评分，也不触发推送。",
    }


@admin.post("/api/actions/news-digest", status_code=202)
async def api_trigger_news_digest():
    job_id = enqueue_news_digest(force=True)
    if job_id is None:
        raise HTTPException(status_code=409, detail="趋势摘要任务已在队列中、正在运行或 NEWS_AI_ENABLED 已关闭")
    return {
        "job_id": job_id,
        "status": "pending",
        "message": "已加入每日 AI 趋势摘要生成队列。",
    }


@admin.post("/api/actions/news-refresh", status_code=202)
async def api_trigger_news_refresh():
    job_id = enqueue_news_refresh()
    if job_id is None:
        raise HTTPException(status_code=409, detail="资讯刷新任务已在队列中、正在运行或 NEWS_ENABLED 已关闭")
    return {
        "job_id": job_id,
        "status": "pending",
        "message": "已加入热点资讯刷新队列。",
    }


@admin.post("/api/actions/push", status_code=202)
async def api_trigger_push():
    job_id = db.create_job_if_not_active("manual_push", {})
    if job_id is None:
        raise HTTPException(status_code=409, detail="立即推送任务已在队列中或正在运行")
    return {
        "job_id": job_id,
        "status": "pending",
        "message": "已加入立即推送队列：尝试发送当前所有到期的待推送消息；此手动操作不受每日自动推送开关限制。",
    }


@admin.get("/api/jobs")
async def api_jobs(limit: int = Query(20, ge=1, le=100)):
    return {"items": db.list_jobs(limit)}


@admin.get("/api/jobs/{job_id}")
async def api_job(job_id: int):
    item = db.get_job(job_id)
    if not item:
        raise HTTPException(status_code=404, detail="Job not found")
    return item


@admin.post("/api/jobs/{job_id}/retry")
async def api_retry_job(job_id: int):
    if not db.retry_job(job_id):
        raise HTTPException(status_code=409, detail="Job is not retryable")
    return {"job_id": job_id, "status": "pending"}


@admin.get("/api/deliveries")
async def api_deliveries(limit: int = Query(30, ge=1, le=100)):
    return {"items": db.list_deliveries(limit)}


@admin.post("/api/deliveries/{delivery_id}/retry")
async def api_retry_delivery(delivery_id: int):
    if not db.retry_delivery(delivery_id):
        raise HTTPException(status_code=409, detail="Delivery not found or already sent")
    return {"delivery_id": delivery_id, "status": "pending"}


app.include_router(admin)
