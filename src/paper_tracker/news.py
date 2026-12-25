import hashlib
import html
import os
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import requests


DEFAULT_FEEDS = [
    ("Autodesk AutoCAD", "https://www.autodesk.com/blogs/autocad/product-news/feed/?redirected=1"),
    ("Dassault CATIA", "https://blog.3ds.com/brands/catia/feed.xml"),
    ("SOLIDWORKS", "https://blogs.solidworks.com/solidworksblog/feed"),
    ("OpenAI", "https://openai.com/news/rss.xml"),
    ("Google DeepMind", "https://deepmind.google/blog/rss.xml"),
    ("Google Research", "https://research.google/blog/rss/"),
    ("Hugging Face", "https://huggingface.co/blog/feed.xml"),
    ("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
]

CAD_TERMS = (
    "cad", "computer-aided design", "solidworks", "catia", "autocad",
    "fusion 360", "inventor", "creo", "onshape", "freecad", "openscad",
    "b-rep", "brep", "boundary representation", "geometry kernel",
    "parametric modeling", "parametric modelling", "solid modeling",
    "solid modelling", "3d modeling", "3d modelling", "product design",
)
AI_TERMS = (
    "artificial intelligence", "machine learning", "deep learning",
    "large language model", "llm", "generative ai", "generative model",
    "ai agent", "agentic", "diffusion model", "neural network",
    "vision-language", "multimodal", "foundation model", "ai-powered",
)
ENGINEERING_TERMS = (
    "engineering", "manufacturing", "robotics", "3d", "geometry",
    "simulation", "digital twin", "industrial", "design automation",
    "computer vision", "spatial computing",
)

TAG_RE = re.compile(r"<[^>]+>")
SPACE_RE = re.compile(r"\s+")
TRAILING_URL_PUNCTUATION = ".,;:!?)]}"


def configured_feeds() -> list[tuple[str, str]]:
    raw = os.getenv("NEWS_FEEDS", "").strip()
    if not raw:
        return DEFAULT_FEEDS[:]
    feeds = []
    for entry in raw.split(";"):
        entry = entry.strip()
        if not entry:
            continue
        if "|" in entry:
            name, url = entry.split("|", 1)
        else:
            url = entry
            name = url.split("/", 3)[2] if "://" in url else "Custom feed"
        name, url = name.strip(), url.strip()
        if name and url.startswith(("https://", "http://")):
            feeds.append((name[:120], url))
    return feeds


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(element: ET.Element, names: set[str]) -> str:
    for child in element.iter():
        if _local_name(child.tag) in names and child.text and child.text.strip():
            return child.text.strip()
    return ""


def _entry_link(element: ET.Element) -> str:
    for child in element.iter():
        if _local_name(child.tag) == "link":
            href = (child.attrib.get("href") or "").strip()
            value = (child.text or "").strip()
            candidate = href or value
            if candidate.startswith(("https://", "http://")):
                return candidate
    return ""


def _parse_date(value: str) -> datetime | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            result = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _clean_text(value: str, max_length: int = 5000) -> str:
    text = html.unescape(value or "")
    text = TAG_RE.sub(" ", text)
    text = SPACE_RE.sub(" ", text).strip()
    return text[:max_length]


def parse_feed(content: bytes, source_name: str, feed_url: str) -> list[dict[str, Any]]:
    root = ET.fromstring(content)
    entries = [node for node in root.iter() if _local_name(node.tag) in {"item", "entry"}]
    results = []
    for entry in entries:
        title = _clean_text(_child_text(entry, {"title"}), 1000)
        url = _entry_link(entry)
        if not title or not url:
            continue
        summary = _clean_text(_child_text(entry, {"description", "summary", "content", "encoded"}))
        date_text = _child_text(entry, {"pubdate", "published", "updated", "date", "issued"})
        published = _parse_date(date_text)
        normalized_date = published.isoformat() if published else ""
        identity = SPACE_RE.sub(" ", title.casefold()).strip()
        title_hash = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        category, score = score_news(title, summary, source_name)
        if score <= 0:
            continue
        results.append({
            "title_hash": title_hash,
            "title": title,
            "summary": summary,
            "url": url.rstrip(TRAILING_URL_PUNCTUATION),
            "published_at": normalized_date,
            "category": category,
            "relevance_score": score,
            "source_name": source_name,
            "source_feed_url": feed_url,
        })
    return results


def _has_term(text: str, term: str) -> bool:
    if term in {"cad", "ai", "llm", "3d"}:
        return bool(re.search(r"\b" + re.escape(term) + r"\b", text))
    return term in text


def score_news(title: str, summary: str, source_name: str = "") -> tuple[str, int]:
    text = f"{title} {summary} {source_name}".casefold()
    cad_hits = sum(1 for term in CAD_TERMS if _has_term(text, term))
    ai_hits = sum(1 for term in AI_TERMS if _has_term(text, term))
    ai_hits += 1 if _has_term(text, "ai") else 0
    engineering_hits = sum(1 for term in ENGINEERING_TERMS if _has_term(text, term))

    if cad_hits and ai_hits:
        return "CAD × AI", min(100, 68 + min(cad_hits, 3) * 5 + min(ai_hits, 3) * 4)
    if cad_hits:
        return "CAD 产业动态", min(78, 46 + min(cad_hits, 4) * 5 + (8 if engineering_hits else 0))
    if ai_hits and engineering_hits:
        return "AI × 工程", min(72, 42 + min(ai_hits, 3) * 5 + min(engineering_hits, 2) * 3)
    return "", 0


def _fetch_feed(
    name: str,
    url: str,
    cutoff: datetime,
    max_per_feed: int,
) -> tuple[list[dict[str, Any]], str | None]:
    try:
        response = requests.get(
            url,
            timeout=15,
            headers={"User-Agent": "PaperTracker-CAD-AI/1.0 (+self-hosted RSS aggregator)"},
        )
        response.raise_for_status()
        entries = parse_feed(response.content, name, url)
        recent = [
            item for item in entries
            if not item["published_at"] or _parse_date(item["published_at"]) >= cutoff
        ]
        recent.sort(key=lambda item: item["published_at"], reverse=True)
        return recent[:max_per_feed], None
    except (requests.RequestException, ET.ParseError, ValueError) as exc:
        return [], f"{name}: {str(exc)[:180]}"


def fetch_and_store(job: dict[str, Any] | None = None) -> str:
    enabled = os.getenv("NEWS_ENABLED", "1").strip().lower()
    if enabled in {"0", "false", "no", "off"}:
        return "热点资讯采集已关闭（NEWS_ENABLED=0）。"

    try:
        lookback_days = max(1, min(365, int(os.getenv("NEWS_LOOKBACK_DAYS", "30"))))
        max_per_feed = max(1, min(200, int(os.getenv("NEWS_MAX_PER_FEED", "60"))))
    except ValueError as exc:
        raise ValueError("NEWS_LOOKBACK_DAYS and NEWS_MAX_PER_FEED must be integers") from exc

    feeds = configured_feeds()
    if not feeds:
        raise RuntimeError("No valid NEWS_FEEDS configured")
    cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    all_items: list[dict[str, Any]] = []
    failures: list[str] = []

    with ThreadPoolExecutor(max_workers=min(10, len(feeds))) as executor:
        futures = [
            executor.submit(_fetch_feed, name, url, cutoff, max_per_feed)
            for name, url in feeds
        ]
        for future in as_completed(futures):
            items, error = future.result()
            all_items.extend(items)
            if error:
                failures.append(error)

    successes = len(feeds) - len(failures)
    if successes == 0:
        raise RuntimeError("All RSS/Atom feeds failed: " + "; ".join(failures[:5]))

    counts = db_store(all_items)
    failure_note = f"；失败来源 {len(failures)} 个" if failures else ""
    return (
        f"热点资讯刷新完成：检查 {successes}/{len(feeds)} 个来源，"
        f"新增 {counts['inserted']} 条、合并更新 {counts['updated']} 条"
        f"（回溯 {lookback_days} 天）{failure_note}。"
    )


def db_store(items: list[dict[str, Any]]) -> dict[str, int]:
    from . import db
    return db.store_news_items(items)
