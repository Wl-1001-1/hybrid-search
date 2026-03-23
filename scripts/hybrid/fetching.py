from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from hybrid.common import (
    _decode_bytes,
    _normalize_pdf_url,
    _normalize_url,
    _resolve_output_path,
    _shorten,
)


def _header_value(headers: Any, name: str) -> str:
    getter = getattr(headers, "get", None)
    if callable(getter):
        return str(getter(name, "") or "")
    return ""


def _extract_filename_from_disposition(disposition: str) -> str:
    if not disposition:
        return ""
    parts = [part.strip() for part in disposition.split(";") if part.strip()]
    for part in parts[1:]:
        lower = part.lower()
        if lower.startswith("filename*="):
            value = part.split("=", 1)[1].strip().strip("\"'")
            if "''" in value:
                value = value.split("''", 1)[1]
            return urllib.parse.unquote(value)
        if lower.startswith("filename="):
            value = part.split("=", 1)[1].strip().strip("\"'")
            return value
    return ""


def _infer_pdf_filename(url: str, headers: Any) -> str:
    disposition = _header_value(headers, "Content-Disposition")
    filename = _extract_filename_from_disposition(disposition)
    if filename:
        return filename
    parsed = urllib.parse.urlparse(url)
    candidate = Path(urllib.parse.unquote(parsed.path)).name or "download.pdf"
    if not candidate.lower().endswith(".pdf"):
        candidate += ".pdf"
    return candidate


def _looks_like_pdf(url: str, content_type: str) -> bool:
    lowered_type = (content_type or "").lower()
    if "application/pdf" in lowered_type:
        return True
    parsed = urllib.parse.urlparse(url)
    return parsed.path.lower().endswith(".pdf")


def _download_pdf(
    url: str,
    *,
    output: str,
    timeout: float,
    overwrite: bool,
) -> dict[str, Any]:
    normalized_url = _normalize_pdf_url(url)
    if not normalized_url:
        return {"ok": False, "error": "missing_url"}

    request = urllib.request.Request(
        normalized_url,
        headers={"User-Agent": "hybrid-search/1.0"},
        method="GET",
    )
    final_url = normalized_url
    content_type = ""
    headers: Any = {}
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final_url = _normalize_url(getattr(response, "geturl", lambda: normalized_url)()) or normalized_url
            headers = getattr(response, "headers", {})
            content_type = _header_value(headers, "Content-Type")
            if not _looks_like_pdf(final_url, content_type):
                return {
                    "ok": False,
                    "error": "not_pdf_response",
                    "url": normalized_url,
                    "final_url": final_url,
                    "content_type": content_type,
                }
            payload = response.read()
    except urllib.error.HTTPError as exc:
        detail = _decode_bytes(exc.read()) if hasattr(exc, "read") else str(exc)
        return {
            "ok": False,
            "error": "http_error",
            "url": normalized_url,
            "detail": _shorten(detail, 320),
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": "request_error",
            "url": normalized_url,
            "detail": str(exc),
        }

    if not payload.startswith(b"%PDF"):
        return {
            "ok": False,
            "error": "invalid_pdf_signature",
            "url": normalized_url,
            "final_url": final_url,
            "content_type": content_type,
        }

    filename = _infer_pdf_filename(final_url, headers)
    output_path = _resolve_output_path(output, filename)
    if output_path.exists() and not overwrite:
        return {
            "ok": False,
            "error": "output_exists",
            "url": normalized_url,
            "output_path": str(output_path),
        }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(payload)
    return {
        "ok": True,
        "url": normalized_url,
        "final_url": final_url,
        "output_path": str(output_path),
        "bytes": len(payload),
        "content_type": content_type,
    }


def _json_request(url: str, *, headers: dict[str, str], body: dict[str, Any], timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(
        url=url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = _decode_bytes(response.read())
    return json.loads(payload)


def _call_tavily_extract(url: str, fetch_cfg: dict[str, Any], timeout: float) -> tuple[bool, str, str]:
    api_key = fetch_cfg["tavily_api_key"]
    if not api_key:
        return False, "tavily", "missing_api_key"
    try:
        data = _json_request(
            f"{fetch_cfg['tavily_base_url']}/extract",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            body={"urls": [url], "format": "markdown"},
            timeout=timeout,
        )
    except urllib.error.HTTPError as exc:
        detail = _decode_bytes(exc.read()) if hasattr(exc, "read") else str(exc)
        return False, "tavily", _shorten(detail, 320)
    except Exception as exc:
        return False, "tavily", str(exc)

    results = data.get("results") if isinstance(data, dict) else None
    if isinstance(results, list) and results:
        content = str(results[0].get("raw_content") or "").strip()
        if content:
            return True, "tavily", content
    return False, "tavily", "empty_content"


def _call_firecrawl_scrape(url: str, fetch_cfg: dict[str, Any], timeout: float) -> tuple[bool, str, str]:
    api_key = fetch_cfg["firecrawl_api_key"]
    if not api_key:
        return False, "firecrawl", "missing_api_key"
    try:
        data = _json_request(
            f"{fetch_cfg['firecrawl_base_url']}/scrape",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            body={
                "url": url,
                "formats": ["markdown"],
                "timeout": 60000,
                "waitFor": 1500,
            },
            timeout=timeout,
        )
    except urllib.error.HTTPError as exc:
        detail = _decode_bytes(exc.read()) if hasattr(exc, "read") else str(exc)
        return False, "firecrawl", _shorten(detail, 320)
    except Exception as exc:
        return False, "firecrawl", str(exc)

    markdown = str(((data.get("data") or {}) if isinstance(data, dict) else {}).get("markdown") or "").strip()
    if markdown:
        return True, "firecrawl", markdown
    return False, "firecrawl", "empty_content"


def _call_tavily_search(query: str, fetch_cfg: dict[str, Any], max_results: int, include_domains: list[str], timeout: float) -> dict[str, Any]:
    api_key = fetch_cfg["tavily_api_key"]
    if not api_key:
        return {"ok": False, "provider": "tavily-search", "error": "missing_api_key"}
    body: dict[str, Any] = {
        "query": query,
        "max_results": max_results,
        "search_depth": "advanced",
        "include_raw_content": False,
        "include_answer": False,
    }
    if include_domains:
        body["include_domains"] = include_domains
    try:
        data = _json_request(
            f"{fetch_cfg['tavily_base_url']}/search",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            body=body,
            timeout=timeout,
        )
    except urllib.error.HTTPError as exc:
        detail = _decode_bytes(exc.read()) if hasattr(exc, "read") else str(exc)
        return {"ok": False, "provider": "tavily-search", "error": _shorten(detail, 320)}
    except Exception as exc:
        return {"ok": False, "provider": "tavily-search", "error": str(exc)}
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list) or not results:
        return {"ok": False, "provider": "tavily-search", "error": "empty_results", "raw": data}
    return {"ok": True, "provider": "tavily-search", "results": results}


def _call_firecrawl_search(query: str, fetch_cfg: dict[str, Any], max_results: int, timeout: float) -> dict[str, Any]:
    api_key = fetch_cfg["firecrawl_api_key"]
    if not api_key:
        return {"ok": False, "provider": "firecrawl-search", "error": "missing_api_key"}
    try:
        data = _json_request(
            f"{fetch_cfg['firecrawl_base_url']}/search",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            body={"query": query, "limit": max_results},
            timeout=timeout,
        )
    except urllib.error.HTTPError as exc:
        detail = _decode_bytes(exc.read()) if hasattr(exc, "read") else str(exc)
        return {"ok": False, "provider": "firecrawl-search", "error": _shorten(detail, 320)}
    except Exception as exc:
        return {"ok": False, "provider": "firecrawl-search", "error": str(exc)}
    results = ((data.get("data") or {}) if isinstance(data, dict) else {}).get("web")
    if not isinstance(results, list) or not results:
        return {"ok": False, "provider": "firecrawl-search", "error": "empty_results", "raw": data}
    return {"ok": True, "provider": "firecrawl-search", "results": results}


def _normalize_tavily_search_sources(data: dict[str, Any]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for item in data.get("results", []) or []:
        if not isinstance(item, dict):
            continue
        url = _normalize_url(item.get("url"))
        if not url:
            continue
        sources.append(
            {
                "url": url,
                "title": str(item.get("title") or ""),
                "snippet": _shorten(str(item.get("content") or ""), 260),
                "origin": "tavily-search",
                "score": item.get("score"),
            }
        )
    return sources


def _normalize_firecrawl_search_sources(data: dict[str, Any]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for item in data.get("results", []) or []:
        if not isinstance(item, dict):
            continue
        url = _normalize_url(item.get("url"))
        if not url:
            continue
        sources.append(
            {
                "url": url,
                "title": str(item.get("title") or ""),
                "snippet": _shorten(str(item.get("description") or ""), 260),
                "origin": "firecrawl-search",
            }
        )
    return sources


def _source_summary(sources: list[dict[str, Any]], provider: str) -> str:
    lines: list[str] = []
    for item in sources[:3]:
        title = str(item.get("title") or item.get("url") or "").strip()
        if not title:
            continue
        snippet = _shorten(str(item.get("snippet") or ""), 180)
        if snippet:
            lines.append(f"- {title}: {snippet}")
        else:
            lines.append(f"- {title}")
    if not lines:
        return ""
    return f"Fallback provider: {provider}\n" + "\n".join(lines)


def _fallback_search(query: str, fetch_cfg: dict[str, Any], *, max_results: int, include_domains: list[str], timeout: float) -> dict[str, Any]:
    tavily_data = _call_tavily_search(query, fetch_cfg, max_results, include_domains, timeout)
    tavily_sources = _normalize_tavily_search_sources(tavily_data) if tavily_data.get("ok") else []
    if tavily_sources:
        return {
            "ok": True,
            "provider": "tavily-search",
            "sources": tavily_sources,
            "summary": _source_summary(tavily_sources, "tavily-search"),
            "tavily": tavily_data,
            "firecrawl": None,
        }

    firecrawl_data = _call_firecrawl_search(query, fetch_cfg, max_results, timeout)
    firecrawl_sources = _normalize_firecrawl_search_sources(firecrawl_data) if firecrawl_data.get("ok") else []
    if firecrawl_sources:
        return {
            "ok": True,
            "provider": "firecrawl-search",
            "sources": firecrawl_sources,
            "summary": _source_summary(firecrawl_sources, "firecrawl-search"),
            "tavily": tavily_data,
            "firecrawl": firecrawl_data,
        }

    return {
        "ok": False,
        "provider": "",
        "sources": [],
        "summary": "",
        "tavily": tavily_data,
        "firecrawl": firecrawl_data,
    }


def _fetch_url(url: str, fetch_cfg: dict[str, Any], timeout: float, max_chars: int) -> dict[str, Any]:
    url = _normalize_url(url)
    ok, provider, content = _call_tavily_extract(url, fetch_cfg, timeout)
    if ok:
        return {
            "ok": True,
            "url": url,
            "provider": provider,
            "content": content[:max_chars] if max_chars > 0 else content,
            "truncated": bool(max_chars > 0 and len(content) > max_chars),
        }

    fallback_ok, fallback_provider, fallback_content = _call_firecrawl_scrape(url, fetch_cfg, timeout)
    if fallback_ok:
        return {
            "ok": True,
            "url": url,
            "provider": fallback_provider,
            "content": fallback_content[:max_chars] if max_chars > 0 else fallback_content,
            "truncated": bool(max_chars > 0 and len(fallback_content) > max_chars),
            "fallbackFrom": provider,
        }

    return {
        "ok": False,
        "url": url,
        "provider": fallback_provider,
        "error": fallback_content,
        "attempted": [provider, fallback_provider],
    }


def _map_site(
    url: str,
    *,
    instructions: str,
    max_depth: int,
    max_breadth: int,
    limit: int,
    timeout: int,
    fetch_cfg: dict[str, Any],
) -> dict[str, Any]:
    api_key = fetch_cfg["tavily_api_key"]
    if not api_key:
        return {"ok": False, "error": "missing_tavily_api_key"}
    try:
        body = {
            "url": url,
            "max_depth": max_depth,
            "max_breadth": max_breadth,
            "limit": limit,
            "timeout": timeout,
        }
        if instructions:
            body["instructions"] = instructions
        data = _json_request(
            f"{fetch_cfg['tavily_base_url']}/map",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            body=body,
            timeout=float(timeout) + 10.0,
        )
    except urllib.error.HTTPError as exc:
        detail = _decode_bytes(exc.read()) if hasattr(exc, "read") else str(exc)
        return {"ok": False, "error": "http_error", "detail": _shorten(detail, 320)}
    except Exception as exc:
        return {"ok": False, "error": "request_error", "detail": str(exc)}

    return {
        "ok": True,
        "base_url": _normalize_url(data.get("base_url")),
        "results": [normalized for item in data.get("results", []) if (normalized := _normalize_url(item))],
        "response_time": data.get("response_time", 0),
    }
