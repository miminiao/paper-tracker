import hashlib
import html
import os
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote, urljoin, urlparse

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
    # TrendRadar's RSS examples, filtered by the same relevance rules.
    ("Hacker News", "https://hnrss.org/frontpage"),
    ("Yahoo Finance", "https://finance.yahoo.com/news/rssindex"),
]

DEFAULT_HTML_SOURCES = [
    ("Anthropic News", "https://www.anthropic.com/news"),
    ("Anthropic Research", "https://www.anthropic.com/research"),
]

DEFAULT_NEWSNOW_SOURCES = [
    ("toutiao", "今日头条热榜", "toutiao.com"),
    ("baidu", "百度热搜", "baidu.com"),
    ("wallstreetcn-hot", "华尔街见闻热榜", "wallstreetcn.com"),
    ("thepaper", "澎湃新闻热榜", "thepaper.cn"),
    ("bilibili-hot-search", "Bilibili 热搜", "bilibili.com"),
    ("cls-hot", "财联社热门", "cls.cn"),
    ("ifeng", "凤凰网热榜", "ifeng.com"),
    ("tieba", "贴吧热榜", "baidu.com"),
    ("weibo", "微博热搜", "weibo.com"),
    ("douyin", "抖音热榜", "douyin.com"),
    ("zhihu", "知乎热榜", "zhihu.com"),
]

CAD_TERMS = (
    "cad", "computer-aided design", "solidworks", "catia", "autocad",
    "fusion 360", "inventor", "creo", "onshape", "freecad", "openscad",
    "b-rep", "brep", "boundary representation", "geometry kernel",
    "parametric modeling", "parametric modelling", "solid modeling",
    "solid modelling", "3d modeling", "3d modelling", "product design",
    "工业软件", "计算机辅助设计", "三维cad", "机械设计", "参数化设计",
    "三维建模", "几何建模", "数字化设计", "产品设计",
)
AI_TERMS = (
    "artificial intelligence", "machine learning", "deep learning",
    "large language model", "llm", "generative ai", "generative model",
    "ai agent", "agentic", "diffusion model", "neural network",
    "vision-language", "multimodal", "foundation model", "ai-powered",
    "anthropic", "claude", "openai", "chatgpt", "gpt-", "gemini",
    "deepseek", "llama", "qwen", "mistral", "copilot", "cursor",
    "windsurf", "codex", "hugging face", "frontier model", "reasoning model",
    "ai model", "model release", "computer use", "aigc",
    "人工智能", "大模型", "语言模型", "智能体", "生成式ai", "生成式人工智能",
    "多模态", "深度学习", "机器学习", "强化学习", "推理模型", "模型训练",
    "模型发布", "开源模型", "ai模型", "计算机视觉", "视觉语言模型",
    "具身智能", "ai编程", "代码生成", "智能编程", "智能助手",
)
ENGINEERING_TERMS = (
    "engineering", "manufacturing", "robotics", "3d", "geometry",
    "simulation", "digital twin", "industrial", "design automation",
    "computer vision", "spatial computing", "工程", "研发", "制造",
    "机器人", "工业", "仿真", "数字孪生",
)

TAG_RE = re.compile(r"<[^>]+>")
SPACE_RE = re.compile(r"\s+")
TRAILING_URL_PUNCTUATION = ".,;:!?)]}"


def configured_feeds() -> list[tuple[str, str]]:
    raw = os.getenv("NEWS_FEEDS", "").strip()
    entries = raw.split(";") if raw else []
    entries.extend(os.getenv("NEWS_EXTRA_FEEDS", "").split(";"))
    feeds = DEFAULT_FEEDS[:] if not raw else []
    for entry in entries:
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
    # Keep the configured source list deterministic and avoid polling the same URL twice.
    seen = set()
    result = []
    for name, url in feeds:
        if url not in seen:
            seen.add(url)
            result.append((name, url))
    return result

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
        result = None
        for date_format in ("%b %d, %Y", "%B %d, %Y"):
            try:
                result = datetime.strptime(value, date_format).replace(tzinfo=timezone.utc)
                break
            except ValueError:
                continue
        if result is None:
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
    """Keep only CAD / 3D engineering-design news; generic AI stories are not relevant."""
    text = f"{title} {summary}".casefold()
    source = (source_name or "").casefold()
    cad_hits = sum(1 for term in CAD_TERMS if _has_term(text, term))
    ai_hits = sum(1 for term in AI_TERMS if _has_term(text, term))
    ai_hits += 1 if _has_term(text, "ai") else 0
    geometry_terms = (
        "computational geometry", "mesh generation", "mesh reconstruction",
        "point cloud", "shape reconstruction", "shape retrieval", "3d vision",
        "3d geometry", "neural implicit", "implicit surface", "surface reconstruction",
        "几何处理", "网格生成", "点云", "形状重建", "形状检索", "三维视觉",
        "三维几何", "曲面重建", "隐式曲面", "几何算法",
    )
    geometry_hits = sum(1 for term in geometry_terms if _has_term(text, term))
    cad_vendor_source = any(name in source for name in (
        "autodesk", "solidworks", "catia", "dassault", "ptc", "siemens nx",
        "creo", "onshape", "freecad",
    ))
    if cad_hits and ai_hits:
        return "CAD × AI", min(100, 72 + min(cad_hits, 3) * 5 + min(ai_hits, 3) * 4)
    if cad_hits or cad_vendor_source:
        return "CAD 产业动态", min(88, 58 + min(cad_hits, 4) * 5 + (8 if cad_vendor_source else 0))
    if geometry_hits and ai_hits:
        return "三维几何与 CAD 相关 AI", min(90, 62 + min(geometry_hits, 3) * 5 + min(ai_hits, 3) * 4)
    if geometry_hits:
        return "三维几何与工程设计", min(78, 54 + min(geometry_hits, 4) * 5)
    return "", 0



class _AnchorCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.active_href = ""
        self.active_text: list[str] = []
        self.links: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a" and not self.active_href:
            attributes = dict(attrs)
            self.active_href = str(attributes.get("href") or "")
            self.active_text = []

    def handle_data(self, data: str) -> None:
        if self.active_href:
            self.active_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self.active_href:
            title = SPACE_RE.sub(" ", "".join(self.active_text)).strip()
            self.links.append((self.active_href, title))
            self.active_href = ""
            self.active_text = []


_DATE_NEAR_LINK = re.compile(
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2}(?:T[^\s\"<>]+)?",
    re.IGNORECASE,
)


def _date_near_link(document: str, href: str) -> str:
    position = document.find(href)
    if position < 0:
        return ""
    context = document[max(0, position - 900):position + 1400]
    candidates = list(_DATE_NEAR_LINK.finditer(context))
    if not candidates:
        return ""
    candidate = min(candidates, key=lambda match: abs(match.start() - min(900, position)))
    parsed = _parse_date(candidate.group(0))
    return parsed.isoformat() if parsed else ""


def parse_anthropic_page(content: bytes, source_name: str, page_url: str) -> list[dict[str, Any]]:
    """Extract article links from Anthropic's public News/Research listing pages."""
    document = content.decode("utf-8", errors="replace")
    parser = _AnchorCollector()
    parser.feed(document)
    found: dict[str, dict[str, Any]] = {}
    for href, title in parser.links:
        if not title or len(title) < 8:
            continue
        url = urljoin(page_url, href)
        parsed_url = urlparse(url)
        if parsed_url.scheme != "https" or parsed_url.hostname not in {"anthropic.com", "www.anthropic.com"}:
            continue
        path_parts = [part for part in parsed_url.path.split("/") if part]
        if len(path_parts) < 2 or path_parts[0] not in {"news", "research"}:
            continue
        if path_parts[1] in {
            "announcements", "product", "company", "alignment", "economics",
            "engineering", "frontier-red-team", "interpretability",
            "societal-impacts", "science", "agents", "security",
        } and len(path_parts) == 2:
            continue
        title = _clean_text(title, 1500)
        url = parsed_url._replace(query="", fragment="").geturl()
        if url in found:
            # Anthropic listing cards may render the title and summary as separate
            # anchors targeting the same article. Preserve the longer description.
            if len(title) > 40 and title != found[url]["title"]:
                found[url]["summary"] = title[:2000]
            continue
        title = title[:500]
        published = _date_near_link(document, href)
        category, score = score_news(title, "", source_name)
        if score <= 0:
            continue
        identity = SPACE_RE.sub(" ", title.casefold()).strip()
        found[url] = {
            "title_hash": hashlib.sha256(identity.encode("utf-8")).hexdigest(),
            "title": title,
            "summary": "",
            "url": url,
            "published_at": published,
            "category": category,
            "relevance_score": score,
            "source_name": source_name,
            "source_feed_url": page_url,
        }
    return list(found.values())


def configured_html_sources() -> list[tuple[str, str]]:
    raw = os.getenv("NEWS_HTML_SOURCES", "").strip()
    if not raw:
        return DEFAULT_HTML_SOURCES[:]
    sources = []
    for entry in raw.split(";"):
        if "|" not in entry:
            continue
        name, url = (part.strip() for part in entry.split("|", 1))
        if name and url.startswith("https://"):
            sources.append((name[:120], url))
    return sources


def _fetch_html_source(name: str, url: str, cutoff: datetime, max_per_feed: int) -> tuple[list[dict[str, Any]], str | None]:
    try:
        response = requests.get(
            url, timeout=15,
            headers={"User-Agent": "PaperTracker-CAD-AI/1.0 (+public page monitor)", "Accept": "text/html"},
        )
        response.raise_for_status()
        entries = parse_anthropic_page(response.content, name, url)
        recent = [
            item for item in entries
            if item["published_at"] and _parse_date(item["published_at"]) and _parse_date(item["published_at"]) >= cutoff
        ]
        return recent[:max_per_feed], None
    except (requests.RequestException, ValueError) as exc:
        return [], f"{name}: {str(exc)[:180]}"


def _newsnow_source_ids() -> list[str]:
    raw = os.getenv("NEWSNOW_SOURCE_IDS", "").strip()
    if not raw:
        return [item[0] for item in DEFAULT_NEWSNOW_SOURCES]
    return list(dict.fromkeys(
        value.strip() for value in re.split(r"[,;]", raw) if value.strip()
    ))


def _newsnow_source_metadata(source_id: str) -> tuple[str, str]:
    for candidate_id, name, domain in DEFAULT_NEWSNOW_SOURCES:
        if source_id == candidate_id:
            return name, domain
    return source_id, ""


def _parse_newsnow_items(payload: Any, source_id: str, api_url: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    rows = payload.get("items")
    if rows is None:
        rows = payload.get("data")
    if isinstance(rows, dict):
        rows = rows.get("items") or rows.get("data")
    if not isinstance(rows, list):
        return []
    source_name, expected_domain = _newsnow_source_metadata(source_id)
    results = []
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        title = _clean_text(str(raw.get("title") or ""), 1000)
        url = str(raw.get("url") or "").strip()
        parsed_url = urlparse(url)
        host = (parsed_url.hostname or "").lower()
        if not title or parsed_url.scheme != "https" or not host:
            continue
        if expected_domain and not (host == expected_domain or host.endswith("." + expected_domain)):
            continue
        extra = raw.get("extra") if isinstance(raw.get("extra"), dict) else {}
        summary = _clean_text(str(
            extra.get("info") or extra.get("hover") or extra.get("description") or raw.get("summary") or ""
        ), 2000)
        date_value = raw.get("pubDate") or raw.get("publishedAt") or extra.get("date") or ""
        published = ""
        if isinstance(date_value, (int, float)):
            timestamp = float(date_value)
            if timestamp > 10_000_000_000:
                timestamp /= 1000
            try:
                published = datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()
            except (ValueError, OSError, OverflowError):
                published = ""
        elif date_value:
            parsed_date = _parse_date(str(date_value))
            published = parsed_date.isoformat() if parsed_date else ""
        category, score = score_news(title, summary, source_name)
        if score <= 0:
            continue
        identity = SPACE_RE.sub(" ", title.casefold()).strip()
        results.append({
            "title_hash": hashlib.sha256(identity.encode("utf-8")).hexdigest(),
            "title": title,
            "summary": summary,
            "url": url,
            "published_at": published,
            "category": category,
            "relevance_score": score,
            "source_name": source_name,
            "source_feed_url": api_url + "?id=" + source_id,
        })
    return results


def _fetch_newsnow_source(source_id: str, api_url: str, cutoff: datetime, max_items: int) -> tuple[list[dict[str, Any]], str | None]:
    source_name, _ = _newsnow_source_metadata(source_id)
    try:
        separator = "&" if "?" in api_url else "?"
        request_url = api_url + separator + "id=" + quote(source_id)
        if os.getenv("NEWSNOW_LATEST", "1").strip().lower() not in {"0", "false", "no", "off"}:
            # Match TrendRadar's bare &latest parameter exactly.
            request_url += "&latest"
        response = requests.get(
            request_url, timeout=12,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
                "Accept": "application/json, text/plain, */*",
            },
        )
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, dict):
            api_status = str(payload.get("status") or "").strip().lower()
            if api_status and api_status not in {"success", "cache", "ok", "200"}:
                raise RuntimeError(f"NewsNow returned status={api_status}")
            rows = payload.get("items")
            if rows is None:
                rows = payload.get("data")
            if isinstance(rows, dict):
                rows = rows.get("items") or rows.get("data")
            if not isinstance(rows, list):
                raise RuntimeError("NewsNow response does not contain an items/data list")
        else:
            raise RuntimeError("NewsNow response is not a JSON object")
        entries = _parse_newsnow_items(payload, source_id, api_url)
        recent = [
            item for item in entries
            if item["published_at"] and _parse_date(item["published_at"]) and _parse_date(item["published_at"]) >= cutoff
        ]
        recent.sort(key=lambda item: item["published_at"], reverse=True)
        return recent[:max_items], None
    except (requests.RequestException, ValueError, RuntimeError) as exc:
        return [], f"{source_name}: {str(exc)[:180]}"




DEFAULT_WEB_SEARCH_QUERIES = [
    "AI for CAD software natural language parametric modeling design automation",
    "text-to-CAD text-to-3D generative design B-rep geometry research",
    "3D geometry processing mesh generation shape reconstruction machine learning",
    "mechanical engineering design CAE CAM PLM AI automation",
    "CAD agents engineering design workflows Autodesk SolidWorks CATIA",
]


def configured_web_search_queries() -> list[str]:
    raw = os.getenv("NEWS_WEB_SEARCH_QUERIES", "").strip()
    candidates = raw.split(";") if raw else DEFAULT_WEB_SEARCH_QUERIES[:]
    return list(dict.fromkeys(
        " ".join(value.split()).strip()
        for value in candidates
        if " ".join(value.split()).strip()
    ))


def _fetch_deepseek_web_search(
    query: str,
    cutoff: datetime,
    api_base: str,
    api_key: str,
    count: int = 8,
) -> tuple[list[dict[str, Any]], str | None]:
    """Fetch a small set of recent, evidence-linked results using TrendRadar's DeepSeek Search API."""
    try:
        effective_query = query.strip()
        date_operator = f"after:{cutoff.date().isoformat()}"
        if not re.search(r"\bafter:\d{4}-\d{2}-\d{2}\b", effective_query, re.IGNORECASE):
            max_query_length = 128 - len(date_operator) - 1
            effective_query = effective_query[:max_query_length].strip() + " " + date_operator
        elif len(effective_query) > 128:
            date_match = re.search(r"\bafter:\d{4}-\d{2}-\d{2}\b", effective_query, re.IGNORECASE)
            base_query = re.sub(r"\bafter:\d{4}-\d{2}-\d{2}\b", "", effective_query, flags=re.IGNORECASE).strip()
            effective_query = base_query[:128 - len(date_match.group(0)) - 1].strip() + " " + date_match.group(0)
        endpoint = api_base.rstrip("/") + "/v1/tools/search"
        response = requests.post(
            endpoint,
            json={"query": effective_query, "count": max(1, min(20, count)), "need_content": False},
            headers={
                "Authorization": "Bearer " + api_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "PaperTracker-CAD-AI/1.0 (+DeepSeek Search)",
            },
            timeout=25,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("DeepSeek Search response is not a JSON object")
        raw_results = payload.get("results")
        if not isinstance(raw_results, list):
            raise RuntimeError("DeepSeek Search response does not contain a results list")

        items = []
        for raw in raw_results:
            if not isinstance(raw, dict):
                continue
            title = _clean_text(str(raw.get("title") or ""), 1000)
            url = str(raw.get("url") or "").strip()
            parsed_url = urlparse(url)
            if not title or parsed_url.scheme != "https" or not parsed_url.hostname:
                continue
            summary = _clean_text(
                str(raw.get("summary") or raw.get("snippet") or raw.get("content") or ""),
                3000,
            )
            published = _parse_date(str(raw.get("date") or ""))
            if not published or published < cutoff:
                continue
            site_name = _clean_text(str(raw.get("site_name") or parsed_url.hostname), 120)
            category, score = score_news(title, summary, site_name)
            if score <= 0:
                continue
            try:
                rerank_score = max(0.0, min(3.0, float(raw.get("rerank_score") or 0.0)))
            except (TypeError, ValueError):
                rerank_score = 0.0
            score = min(100, score + round(rerank_score / 3.0 * 12))
            identity = SPACE_RE.sub(" ", title.casefold()).strip()
            items.append({
                "title_hash": hashlib.sha256(identity.encode("utf-8")).hexdigest(),
                "title": title,
                "summary": summary,
                "url": url,
                "published_at": published.isoformat() if published else "",
                "category": category,
                "relevance_score": score,
                "source_name": site_name,
                "source_feed_url": endpoint,
            })
        return items, None
    except (requests.RequestException, ValueError, RuntimeError) as exc:
        return [], f"DeepSeek Search [{query[:60]}]: {str(exc)[:180]}"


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
            if item["published_at"] and _parse_date(item["published_at"]) and _parse_date(item["published_at"]) >= cutoff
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
        candidate_hours = max(1, min(168, int(os.getenv("NEWS_AI_LOOKBACK_HOURS", "36").strip() or "36")))
        max_per_feed = max(1, min(200, int(os.getenv("NEWS_MAX_PER_FEED", "60"))))
        newsnow_max = max(1, min(100, int(os.getenv("NEWSNOW_MAX_PER_SOURCE", "35"))))
        newsnow_interval = max(0.5, min(30.0, float(os.getenv("NEWSNOW_REQUEST_INTERVAL_SECONDS", "2"))))
        web_search_count = max(1, min(20, int(os.getenv("NEWS_WEB_SEARCH_COUNT", "8"))))
        web_search_interval = max(0.5, min(30.0, float(os.getenv("NEWS_WEB_SEARCH_INTERVAL_SECONDS", "2"))))
    except ValueError as exc:
        raise ValueError("News collection count, interval, and NEWS_AI_LOOKBACK_HOURS settings must be numeric") from exc

    # Use the same candidate window for collection, LLM analysis, and retention.
    from . import db
    db.prune_news_data(candidate_hours)
    feeds = configured_feeds()
    html_sources = configured_html_sources()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=candidate_hours)
    all_items: list[dict[str, Any]] = []
    failures: list[str] = []
    feed_jobs = []
    with ThreadPoolExecutor(max_workers=min(10, max(1, len(feeds) + len(html_sources)))) as executor:
        feed_jobs.extend(
            executor.submit(_fetch_feed, name, url, cutoff, max_per_feed)
            for name, url in feeds
        )
        feed_jobs.extend(
            executor.submit(_fetch_html_source, name, url, cutoff, max_per_feed)
            for name, url in html_sources
        )
        for future in as_completed(feed_jobs):
            items, error = future.result()
            all_items.extend(items)
            if error:
                failures.append(error)

    newsnow_enabled = os.getenv("NEWSNOW_ENABLED", "1").strip().lower() not in {"0", "false", "no", "off"}
    newsnow_url = os.getenv("NEWSNOW_API_URL", "https://newsnow.busiyi.world/api/s").strip()
    newsnow_ids = _newsnow_source_ids() if newsnow_enabled and newsnow_url else []
    if newsnow_ids:
        # NewsNow is a shared public service; poll sequentially to avoid burst traffic.
        for index, source_id in enumerate(newsnow_ids):
            items, error = _fetch_newsnow_source(source_id, newsnow_url, cutoff, newsnow_max)
            all_items.extend(items)
            if error:
                failures.append(error)
            if index + 1 < len(newsnow_ids):
                time.sleep(newsnow_interval)

    web_search_enabled = os.getenv("NEWS_WEB_SEARCH_ENABLED", "0").strip().lower() not in {"0", "false", "no", "off"}
    web_search_queries = configured_web_search_queries() if web_search_enabled else []
    web_search_key = (
        os.getenv("NEWS_WEB_SEARCH_API_KEY", "").strip()
        or os.getenv("DEEPSEEK_API_KEY", "").strip()
        or os.getenv("OPENAI_API_KEY", "").strip()
    )
    web_search_base = os.getenv("NEWS_WEB_SEARCH_API_BASE_URL", "").strip() or "https://api.deepseek.com"
    if web_search_base.rstrip("/").endswith("/v1"):
        web_search_base = web_search_base.rstrip("/")[:-3]
    web_search_attempted = 0
    if web_search_queries and not web_search_key:
        failures.append("DeepSeek Search: missing NEWS_WEB_SEARCH_API_KEY / OPENAI_API_KEY")
        web_search_attempted = 1
    elif web_search_queries:
        web_search_attempted = len(web_search_queries)
        for index, query in enumerate(web_search_queries):
            items, error = _fetch_deepseek_web_search(
                query, cutoff, web_search_base, web_search_key, web_search_count,
            )
            all_items.extend(items)
            if error:
                failures.append(error)
            if index + 1 < len(web_search_queries):
                time.sleep(web_search_interval)

    attempted = len(feeds) + len(html_sources) + len(newsnow_ids) + web_search_attempted
    successes = attempted - len(failures)
    if successes == 0:
        raise RuntimeError("All news sources failed: " + "; ".join(failures[:5]))

    counts = db_store(all_items)
    retention = db.prune_news_data(candidate_hours)
    failure_note = f"；失败来源 {len(failures)} 个" if failures else ""
    return (
        f"热点资讯刷新完成：检查 {successes}/{attempted} 个来源，"
        f"新增 {counts['inserted']} 条、合并更新 {counts['updated']} 条"
        f"（仅保留最近 {candidate_hours} 小时，清理旧资讯 {retention['news_items_deleted']} 条）{failure_note}。"
    )


def db_store(items: list[dict[str, Any]]) -> dict[str, int]:
    from . import db
    return db.store_news_items(items)
