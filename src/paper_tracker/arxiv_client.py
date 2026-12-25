import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests

API = "https://export.arxiv.org/api/query"
ATOM = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
OPEN_SEARCH = "{http://a9.com/-/spec/opensearch/1.1/}totalResults"
PAGE_SIZE = 100
MAX_RESULTS_PER_QUERY = max(100, int(os.getenv("ARXIV_MAX_RESULTS_PER_QUERY", "2000").strip() or "2000"))

QUERIES = [
    ("CAD design", '(ti:"computer-aided design" OR abs:"computer-aided design" OR ti:"parametric CAD" OR abs:"parametric CAD" OR ti:"CAD generation" OR abs:"CAD generation" OR ti:"text-to-CAD" OR abs:"text-to-CAD" OR ti:"image-to-CAD" OR abs:"image-to-CAD")'),
    ("B-rep and geometry", '(ti:"B-rep" OR abs:"B-rep" OR ti:BREP OR abs:BREP OR ti:"boundary representation" OR abs:"boundary representation" OR ti:"solid modeling" OR abs:"solid modeling" OR ti:"geometric modeling" OR abs:"geometric modeling" OR ti:"geometry kernel" OR abs:"geometry kernel")'),
    ("CAD automation", '(ti:"CAD agent" OR abs:"CAD agent" OR ti:"LLM for CAD" OR abs:"LLM for CAD" OR ti:"sketch constraint" OR abs:"sketch constraint" OR ti:"feature-based modeling" OR abs:"feature-based modeling" OR ti:"programmatic CAD" OR abs:"programmatic CAD" OR ti:"CAD code generation" OR abs:"CAD code generation")'),
    ("Transferable 3D", '((ti:"3D shape generation" OR abs:"3D shape generation" OR ti:"3D reconstruction" OR abs:"3D reconstruction" OR ti:"3D geometry" OR abs:"3D geometry") AND (all:CAD OR all:geometry OR all:design OR all:engineering))'),
]

def _clean(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()

def _arxiv_id(url: str) -> str:
    match = re.search(r"/abs/([^?#]+)", url)
    value = match.group(1) if match else url.rsplit("/", 1)[-1]
    return re.sub(r"v\d+$", "", value)

def parse_feed(content: bytes, matched_query: str = "") -> list[dict]:
    root = ET.fromstring(content)
    output = []
    for entry in root.findall("a:entry", ATOM):
        url = _clean(entry.findtext("a:id", default="", namespaces=ATOM))
        if not url:
            continue
        aid = _arxiv_id(url)
        published = _clean(entry.findtext("a:published", default="", namespaces=ATOM))
        updated = _clean(entry.findtext("a:updated", default="", namespaces=ATOM))
        authors = [_clean(x.findtext("a:name", default="", namespaces=ATOM)) for x in entry.findall("a:author", ATOM)]
        categories = [x.attrib.get("term", "") for x in entry.findall("a:category", ATOM) if x.attrib.get("term")]
        output.append({
            "arxiv_id": aid,
            "title": _clean(entry.findtext("a:title", default="", namespaces=ATOM)),
            "abstract": _clean(entry.findtext("a:summary", default="", namespaces=ATOM)),
            "comment": _clean(entry.findtext("arxiv:comment", default="", namespaces=ATOM)),
            "authors": [x for x in authors if x],
            "published": published,
            "updated": updated,
            "categories": categories,
            "matched_queries": [matched_query] if matched_query else [],
            "url": url.replace("http://", "https://"),
            "pdf_url": "https://arxiv.org/pdf/" + aid,
        })
    return output

def _request(params: dict) -> bytes:
    headers = {"User-Agent": "paper-tracker-cad-ai/2.0 (contact: configured by operator)"}
    for attempt in range(4):
        response = requests.get(API, params=params, headers=headers, timeout=90)
        if response.status_code == 429 or response.status_code >= 500:
            time.sleep(min(30, 3 * (attempt + 1)))
            continue
        response.raise_for_status()
        return response.content
    raise RuntimeError("arXiv API failed after retries")

def _fetch_segment(label: str, query: str, start: datetime, end: datetime) -> list[dict]:
    start_s = start.strftime("%Y%m%d%H%M")
    end_s = end.strftime("%Y%m%d%H%M")
    search = "(" + query + ") AND submittedDate:[" + start_s + " TO " + end_s + "]"
    first_params = {
        "search_query": search, "start": 0, "max_results": PAGE_SIZE,
        "sortBy": "submittedDate", "sortOrder": "ascending",
    }
    first_xml = _request(first_params)
    root = ET.fromstring(first_xml)
    try:
        total = int(root.findtext(OPEN_SEARCH, default="0"))
    except (TypeError, ValueError):
        total = 0

    if total > MAX_RESULTS_PER_QUERY and (end - start) > timedelta(days=1):
        midpoint = (start + (end - start) / 2).replace(second=0, microsecond=0)
        right_start = midpoint + timedelta(minutes=1)
        if right_start >= end:
            pass
        else:
            left = _fetch_segment(label, query, start, midpoint)
            time.sleep(3.1)
            right = _fetch_segment(label, query, right_start, end)
            return left + right

    results = parse_feed(first_xml, label)
    cap = min(total, MAX_RESULTS_PER_QUERY)
    offset = len(results)
    while offset < cap:
        time.sleep(3.1)
        params = dict(first_params)
        params["start"] = offset
        params["max_results"] = min(PAGE_SIZE, cap - offset)
        chunk = parse_feed(_request(params), label)
        if not chunk:
            break
        results.extend(chunk)
        offset += len(chunk)
    return results



def fetch_by_ids(arxiv_ids: list[str], batch_size: int = 50) -> list[dict]:
    """Fetch current arXiv metadata, especially author comments, for known IDs."""
    normalized = list(dict.fromkeys(str(value).strip() for value in arxiv_ids if str(value).strip()))
    if not normalized:
        return []
    batch_size = max(1, min(100, batch_size))
    papers: dict[str, dict] = {}
    for offset in range(0, len(normalized), batch_size):
        batch = normalized[offset:offset + batch_size]
        payload = _request({
            "id_list": ",".join(batch),
            "start": 0,
            "max_results": len(batch),
        })
        for paper in parse_feed(payload):
            papers[paper["arxiv_id"]] = paper
        if offset + batch_size < len(normalized):
            time.sleep(3.1)
    return [papers[arxiv_id] for arxiv_id in normalized if arxiv_id in papers]

def fetch_range(start: datetime, end: datetime, progress=None) -> list[dict]:
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    start = start.astimezone(timezone.utc)
    end = end.astimezone(timezone.utc)
    if end < start:
        raise ValueError("End date must not be earlier than start date")

    merged: dict[str, dict] = {}
    for query_index, (label, query) in enumerate(QUERIES, 1):
        entries = _fetch_segment(label, query, start, end)
        for paper in entries:
            existing = merged.get(paper["arxiv_id"])
            if existing is None:
                merged[paper["arxiv_id"]] = paper
            else:
                existing["matched_queries"] = sorted(set(existing["matched_queries"] + paper["matched_queries"]))
                if paper["updated"] > existing["updated"]:
                    existing["updated"] = paper["updated"]
        if progress:
            progress(query_index, len(QUERIES), "arXiv 检索：" + label)
        if query_index < len(QUERIES):
            time.sleep(3.1)
    return sorted(merged.values(), key=lambda x: x["published"])
