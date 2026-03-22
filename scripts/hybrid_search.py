#!/usr/bin/env python3

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


DEFAULT_TAVILY_URL = "https://api.tavily.com"
DEFAULT_FIRECRAWL_URL = "https://api.firecrawl.dev/v2"
SEARCH_ENGINES = ("auto", "exa", "grok", "hybrid", "tavily", "firecrawl")

DOC_KEYWORDS = {
    "official",
    "docs",
    "documentation",
    "api",
    "reference",
    "pricing",
    "parameter",
    "parameters",
    "spec",
    "specification",
    "官网",
    "官方",
    "文档",
    "接口",
    "参数",
    "定价",
    "价格",
    "规范",
}
LIVE_KEYWORDS = {
    "latest",
    "recent",
    "recently",
    "today",
    "now",
    "new",
    "breaking",
    "update",
    "updates",
    "what changed",
    "news",
    "最新",
    "最近",
    "近期",
    "现在",
    "今天",
    "更新",
    "动态",
}
SOCIAL_KEYWORDS = {
    "twitter",
    "x.com",
    "reddit",
    "discord",
    "forum",
    "community",
    "people saying",
    "sentiment",
    "discussion",
    "discourse",
    "社区",
    "讨论",
    "反馈",
    "舆情",
}
COMPARE_KEYWORDS = {
    "compare",
    "comparison",
    "versus",
    "vs",
    "community interpretation",
    "agreement",
    "conflict",
    "官方和社区",
    "官方与社区",
    "社区解读",
    "对比",
    "比较",
    "冲突",
}


def _skill_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _default_config_paths() -> list[Path]:
    root = _skill_root()
    home = Path.home()
    return [
        home / ".codex" / "config" / "hybrid-search.json",
        root / "config.json",
    ]


def _load_json_file(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            value = json.load(handle)
    except FileNotFoundError:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"config at {path} must be a JSON object")
    return value


def _resolve_config(explicit_path: str) -> tuple[dict[str, Any], list[str], str]:
    if explicit_path:
        path = Path(explicit_path).expanduser().resolve()
        return _load_json_file(path), [str(path)], str(path)

    merged: dict[str, Any] = {}
    used: list[str] = []
    for path in _default_config_paths():
        if path.exists():
            merged.update(_load_json_file(path))
            used.append(str(path))
    primary = used[-1] if used else str(_skill_root() / "config.json")
    return merged, used, primary


def _resolve_path(raw: str | None, fallback: Path) -> Path:
    if not raw:
        return fallback.resolve()
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (_skill_root() / path).resolve()
    return path


def _resolve_output_path(raw: str | None, fallback_name: str) -> Path:
    path = Path(raw or fallback_name).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    return path


def _mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}{'*' * (len(value) - 8)}{value[-4:]}"


def _normalize_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _normalize_url(value: str | None) -> str:
    url = str(value or "").strip()
    if not url:
        return ""
    url = url.strip('<>[]{}"\'')
    url = url.lstrip(chr(96))
    while url:
        trimmed = url.rstrip(".,;:!*_`")
        if trimmed == url:
            return url
        url = trimmed
    return ""


def _normalize_pdf_url(value: str | None) -> str:
    url = _normalize_url(value)
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url)
    if parsed.netloc.lower() == "arxiv.org" and parsed.path.startswith("/abs/"):
        paper_id = parsed.path[len("/abs/"):].strip("/")
        if paper_id:
            pdf_path = f"/pdf/{paper_id}.pdf"
            return urllib.parse.urlunparse(parsed._replace(path=pdf_path, params="", query="", fragment=""))
    return url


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
        detail = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else str(exc)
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


def _shorten(text: str | None, limit: int = 240) -> str:
    if not text:
        return ""
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _contains_any(text: str, keywords: set[str]) -> bool:
    lowered = text.lower()
    return any(keyword in lowered for keyword in keywords)


def _defaults(config: dict[str, Any]) -> dict[str, int]:
    raw = config.get("defaults") if isinstance(config.get("defaults"), dict) else {}
    return {
        "num": int(raw.get("num", 5)),
        "fetch_top": int(raw.get("fetch_top", 3)),
        "fetch_concurrency": int(raw.get("fetch_concurrency", 3)),
        "fetch_max_chars": int(raw.get("fetch_max_chars", 4000)),
    }


def _tool_paths() -> dict[str, Path]:
    scripts_root = _skill_root() / "scripts"
    return {
        "exa": scripts_root / "exa_search.py",
        "grok": scripts_root / "grok_search.py",
    }


def _backend_section(config: dict[str, Any], name: str) -> dict[str, Any]:
    raw = config.get(name)
    return raw if isinstance(raw, dict) else {}


def _runtime_dir() -> Path:
    path = _skill_root() / "runtime"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _prepare_backend_config(name: str, config: dict[str, Any]) -> Path:
    path = _runtime_dir() / f"{name}.backend.json"
    section = _backend_section(config, name)
    path.write_text(json.dumps(section, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _fetch_config(config: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    tavily_cfg = config.get("tavily") if isinstance(config.get("tavily"), dict) else {}
    firecrawl_cfg = config.get("firecrawl") if isinstance(config.get("firecrawl"), dict) else {}
    return {
        "tavily_api_key": (getattr(args, "tavily_api_key", "") or os.environ.get("TAVILY_API_KEY", "") or str(tavily_cfg.get("api_key") or "")).strip(),
        "tavily_base_url": (os.environ.get("TAVILY_API_URL", "") or str(tavily_cfg.get("base_url") or "") or DEFAULT_TAVILY_URL).strip().rstrip("/"),
        "firecrawl_api_key": (getattr(args, "firecrawl_api_key", "") or os.environ.get("FIRECRAWL_API_KEY", "") or str(firecrawl_cfg.get("api_key") or "")).strip(),
        "firecrawl_base_url": (os.environ.get("FIRECRAWL_API_URL", "") or str(firecrawl_cfg.get("base_url") or "") or DEFAULT_FIRECRAWL_URL).strip().rstrip("/"),
    }


def _json_request(url: str, *, headers: dict[str, str], body: dict[str, Any], timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(
        url=url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read().decode("utf-8", errors="replace")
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
        detail = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else str(exc)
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
        detail = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else str(exc)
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
        detail = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else str(exc)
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
        detail = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else str(exc)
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
        detail = exc.read().decode("utf-8", errors="replace") if hasattr(exc, "read") else str(exc)
        return {"ok": False, "error": "http_error", "detail": _shorten(detail, 320)}
    except Exception as exc:
        return {"ok": False, "error": "request_error", "detail": str(exc)}

    return {
        "ok": True,
        "base_url": _normalize_url(data.get("base_url")),
        "results": [normalized for item in data.get("results", []) if (normalized := _normalize_url(item))],
        "response_time": data.get("response_time", 0),
    }


def _run_json_command(command: list[str]) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except Exception as exc:
        return {
            "ok": False,
            "error": "subprocess_failed",
            "detail": str(exc),
            "command": command,
        }

    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()
    if not stdout:
        return {
            "ok": False,
            "error": "empty_stdout",
            "detail": stderr or f"exit_code={proc.returncode}",
            "command": command,
        }

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return {
            "ok": False,
            "error": "invalid_json",
            "detail": _shorten(stdout, 600),
            "stderr": _shorten(stderr, 320),
            "command": command,
        }

    if not isinstance(data, dict):
        return {
            "ok": False,
            "error": "invalid_shape",
            "detail": "command output was not a JSON object",
            "command": command,
        }

    data.setdefault("ok", proc.returncode == 0 and not data.get("error"))
    if stderr:
        data["stderr"] = stderr
    if proc.returncode != 0:
        data.setdefault("error", f"exit_{proc.returncode}")
    return data


def _resolve_exa_mode(mode: str, fetch_top: int) -> str:
    if mode in {"source", "docs", "auto"}:
        return "research" if fetch_top > 0 else "search"
    return "research"


def _resolve_grok_mode(mode: str) -> str:
    if mode in {"news", "social", "research", "docs-compare"}:
        return mode
    return "general"


def _classify_route(query: str, mode: str, include_domains: list[str], fetch_top: int, engine: str = "auto") -> dict[str, Any]:
    requested_engine = (engine or "auto").strip() or "auto"
    if requested_engine == "exa":
        exa_mode = _resolve_exa_mode(mode, fetch_top)
        return {
            "engine": "exa",
            "exa_mode": exa_mode,
            "grok_mode": "",
            "reason": f"explicit engine override chose Exa ({exa_mode})",
        }
    if requested_engine == "grok":
        grok_mode = _resolve_grok_mode(mode)
        return {
            "engine": "grok",
            "exa_mode": "",
            "grok_mode": grok_mode,
            "reason": f"explicit engine override chose Grok ({grok_mode})",
        }
    if requested_engine == "hybrid":
        return {
            "engine": "hybrid",
            "exa_mode": _resolve_exa_mode(mode, fetch_top),
            "grok_mode": _resolve_grok_mode(mode),
            "reason": "explicit engine override chose hybrid",
        }
    if requested_engine == "tavily":
        return {
            "engine": "tavily",
            "exa_mode": "",
            "grok_mode": "",
            "reason": "explicit engine override chose Tavily search",
        }
    if requested_engine == "firecrawl":
        return {
            "engine": "firecrawl",
            "exa_mode": "",
            "grok_mode": "",
            "reason": "explicit engine override chose Firecrawl search",
        }

    if mode == "source":
        return {
            "engine": "exa",
            "exa_mode": "research" if fetch_top > 0 else "search",
            "grok_mode": "",
            "reason": "explicit source mode",
        }
    if mode == "docs":
        return {
            "engine": "exa",
            "exa_mode": "research" if fetch_top > 0 else "search",
            "grok_mode": "",
            "reason": "explicit docs mode; wrapper avoids exa docs default domain lock-in",
        }
    if mode in {"news", "social", "research"}:
        return {
            "engine": "grok",
            "exa_mode": "",
            "grok_mode": mode,
            "reason": f"explicit {mode} mode",
        }
    if mode == "docs-compare":
        return {
            "engine": "hybrid",
            "exa_mode": "research",
            "grok_mode": "docs-compare",
            "reason": "explicit docs-compare mode",
        }
    if mode == "hybrid":
        return {
            "engine": "hybrid",
            "exa_mode": "research",
            "grok_mode": "research",
            "reason": "explicit hybrid mode",
        }

    has_docs = bool(include_domains) or _contains_any(query, DOC_KEYWORDS)
    has_live = _contains_any(query, LIVE_KEYWORDS)
    has_social = _contains_any(query, SOCIAL_KEYWORDS)
    has_compare = _contains_any(query, COMPARE_KEYWORDS)

    if has_compare or (has_docs and (has_live or has_social)) or fetch_top > 0:
        return {
            "engine": "hybrid",
            "exa_mode": "research",
            "grok_mode": "docs-compare" if has_docs and (has_social or has_compare) else "research",
            "reason": "auto route chose hybrid because the query mixes source retrieval with synthesis or crawling",
        }
    if has_docs:
        return {
            "engine": "exa",
            "exa_mode": "search",
            "grok_mode": "",
            "reason": "auto route chose Exa for source-first lookup",
        }
    if has_social:
        return {
            "engine": "grok",
            "exa_mode": "",
            "grok_mode": "social",
            "reason": "auto route chose Grok for discourse-heavy lookup",
        }
    if has_live:
        return {
            "engine": "grok",
            "exa_mode": "",
            "grok_mode": "news",
            "reason": "auto route chose Grok for freshness-sensitive lookup",
        }
    return {
        "engine": "exa",
        "exa_mode": "search",
        "grok_mode": "",
        "reason": "auto route defaulted to Exa for low-noise source retrieval",
    }


def _build_exa_command(
    args: argparse.Namespace,
    route: dict[str, Any],
    paths: dict[str, Path],
    config: dict[str, Any],
    num_results: int,
) -> list[str]:
    command = [
        sys.executable,
        str(paths["exa"]),
    ]
    backend_config = _prepare_backend_config("exa", config)
    command.extend(["--config", str(backend_config)])
    command.extend([
        route["exa_mode"],
        "--query",
        args.query,
        "--num",
        str(num_results),
    ])
    include_domains = _normalize_csv(args.include_domains)
    exclude_domains = _normalize_csv(args.exclude_domains)
    if include_domains:
        command.extend(["--include-domains", ",".join(include_domains)])
    if exclude_domains:
        command.extend(["--exclude-domains", ",".join(exclude_domains)])
    if args.start_date:
        command.extend(["--start-date", args.start_date])
    if args.exa_profile:
        command.extend(["--profile", args.exa_profile])
    if args.exa_text and route["exa_mode"] == "search":
        command.append("--text")
    if args.exa_highlights and route["exa_mode"] == "search":
        command.append("--highlights")
    return command


def _build_grok_command(
    args: argparse.Namespace,
    route: dict[str, Any],
    paths: dict[str, Path],
    config: dict[str, Any],
) -> list[str]:
    command = [
        sys.executable,
        str(paths["grok"]),
    ]
    backend_config = _prepare_backend_config("grok", config)
    command.extend(["--config", str(backend_config)])
    command.extend([
        "--query",
        args.query,
        "--mode",
        route["grok_mode"],
    ])
    if args.grok_profile:
        command.extend(["--profile", args.grok_profile])
    if args.ignore_cooldown:
        command.append("--ignore-cooldown")
    return command

def _normalize_exa_sources(exa_data: dict[str, Any]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for item in exa_data.get("results", []) or []:
        if not isinstance(item, dict):
            continue
        url = _normalize_url(item.get("url"))
        if not url:
            continue
        text = str(item.get("text") or "").strip()
        highlights = item.get("highlights") if isinstance(item.get("highlights"), list) else []
        snippet = ""
        if highlights:
            snippet = " ".join(str(part) for part in highlights[:3])
        elif text:
            snippet = _shorten(text, 260)
        sources.append(
            {
                "url": url,
                "title": str(item.get("title") or ""),
                "snippet": snippet,
                "origin": "exa",
                "score": item.get("score"),
                "publishedDate": item.get("publishedDate"),
            }
        )
    return sources


def _normalize_grok_sources(grok_data: dict[str, Any]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for item in grok_data.get("sources", []) or []:
        if not isinstance(item, dict):
            continue
        url = _normalize_url(item.get("url"))
        if not url:
            continue
        sources.append(
            {
                "url": url,
                "title": str(item.get("title") or ""),
                "snippet": str(item.get("snippet") or ""),
                "origin": "grok",
            }
        )
    return sources


def _dedupe_sources(*source_lists: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for source_list in source_lists:
        for item in source_list or []:
            url = _normalize_url(item.get("url"))
            if not url or url in seen:
                continue
            seen.add(url)
            item["url"] = url
            merged.append(item)
    return merged


def _exa_summary(exa_data: dict[str, Any]) -> str:
    lines: list[str] = []
    for item in (exa_data.get("results") or [])[:3]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("url") or "").strip()
        if not title:
            continue
        body = ""
        if item.get("text"):
            body = _shorten(str(item.get("text")), 180)
        elif isinstance(item.get("highlights"), list) and item.get("highlights"):
            body = _shorten(" ".join(str(part) for part in item.get("highlights")[:3]), 180)
        elif item.get("publishedDate"):
            body = f"published {item.get('publishedDate')}"
        if body:
            lines.append(f"- {title}: {body}")
        else:
            lines.append(f"- {title}")
    return "\n".join(lines)


def _search_command(args: argparse.Namespace, config: dict[str, Any], *, crawl_default: bool = False) -> dict[str, Any]:
    started = time.time()
    defaults = _defaults(config)
    paths = _tool_paths()
    include_domains = _normalize_csv(args.include_domains)
    num_results = args.num or defaults["num"]
    fetch_top = args.fetch_top or (defaults["fetch_top"] if crawl_default else 0)
    requested_engine = (getattr(args, "engine", "auto") or "auto").strip() or "auto"
    allow_fallback_search = requested_engine == "auto"
    route = _classify_route(args.query, args.mode, include_domains, fetch_top, requested_engine)
    fetch_cfg = _fetch_config(config, args)

    exa_data: dict[str, Any] | None = None
    grok_data: dict[str, Any] | None = None
    backend_data: dict[str, Any] | None = None

    def run_exa() -> dict[str, Any]:
        if not paths["exa"].exists():
            return {"ok": False, "error": "missing_exa_script", "detail": str(paths["exa"])}
        return _run_json_command(_build_exa_command(args, route, paths, config, num_results))

    def run_grok() -> dict[str, Any]:
        if not paths["grok"].exists():
            return {"ok": False, "error": "missing_grok_script", "detail": str(paths["grok"])}
        return _run_json_command(_build_grok_command(args, route, paths, config))

    def run_tavily_search() -> dict[str, Any]:
        return _call_tavily_search(args.query, fetch_cfg, num_results, include_domains, float(args.fetch_timeout))

    def run_firecrawl_search() -> dict[str, Any]:
        return _call_firecrawl_search(args.query, fetch_cfg, num_results, float(args.fetch_timeout))

    if route["engine"] == "exa":
        exa_data = run_exa()
    elif route["engine"] == "grok":
        grok_data = run_grok()
    elif route["engine"] == "tavily":
        backend_data = run_tavily_search()
    elif route["engine"] == "firecrawl":
        backend_data = run_firecrawl_search()
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            exa_future = executor.submit(run_exa)
            grok_future = executor.submit(run_grok)
            exa_data = exa_future.result()
            grok_data = grok_future.result()

    exa_sources = _normalize_exa_sources(exa_data or {})
    grok_sources = _normalize_grok_sources(grok_data or {})
    backend_sources: list[dict[str, Any]] = []
    if route["engine"] == "tavily":
        backend_sources = _normalize_tavily_search_sources(backend_data or {})
    elif route["engine"] == "firecrawl":
        backend_sources = _normalize_firecrawl_search_sources(backend_data or {})
    sources = _dedupe_sources(exa_sources, grok_sources, backend_sources)

    fallback_data: dict[str, Any] | None = None
    if not sources and allow_fallback_search:
        fallback_data = _fallback_search(
            args.query,
            fetch_cfg,
            max_results=num_results,
            include_domains=include_domains,
            timeout=float(args.fetch_timeout),
        )
        if fallback_data.get("ok"):
            sources = _dedupe_sources(sources, fallback_data.get("sources") or [])

    fetch_max_chars = args.fetch_max_chars or defaults["fetch_max_chars"]
    fetch_concurrency = max(1, args.fetch_concurrency or defaults["fetch_concurrency"])
    fetched: list[dict[str, Any]] = []
    if fetch_top > 0 and sources:
        top_urls = [item["url"] for item in sources[:fetch_top]]
        with concurrent.futures.ThreadPoolExecutor(max_workers=fetch_concurrency) as executor:
            futures = [
                executor.submit(_fetch_url, url, fetch_cfg, float(args.fetch_timeout), fetch_max_chars)
                for url in top_urls
            ]
            fetched = [future.result() for future in futures]

    overall_ok = bool(
        (exa_data and exa_data.get("ok"))
        or (grok_data and grok_data.get("ok"))
        or (backend_data and backend_data.get("ok"))
        or (fallback_data and fallback_data.get("ok"))
    )
    summary = ""
    if grok_data and grok_data.get("ok") and grok_data.get("content"):
        summary = str(grok_data.get("content") or "")
    elif exa_data and exa_data.get("ok"):
        summary = _exa_summary(exa_data)
    elif backend_data and backend_data.get("ok"):
        summary = _source_summary(backend_sources, str(backend_data.get("provider") or route["engine"] or ""))
    elif fallback_data and fallback_data.get("ok"):
        summary = str(fallback_data.get("summary") or "")

    return {
        "ok": overall_ok,
        "command": "crawl" if crawl_default else "search",
        "query": args.query,
        "route": {
            "requested_mode": args.mode,
            "requested_engine": requested_engine,
            "resolved_engine": route["engine"],
            "exa_mode": route["exa_mode"],
            "grok_mode": route["grok_mode"],
            "fallback_search_enabled": allow_fallback_search,
            "reason": route["reason"],
        },
        "summary": summary,
        "sources": sources,
        "fetched": fetched,
        "exa": exa_data,
        "grok": grok_data,
        "searchBackend": backend_data,
        "fallbackSearch": fallback_data,
        "elapsed_ms": int((time.time() - started) * 1000),
    }


def _route_command(args: argparse.Namespace) -> dict[str, Any]:
    requested_engine = (getattr(args, "engine", "auto") or "auto").strip() or "auto"
    route = _classify_route(args.query, args.mode, _normalize_csv(args.include_domains), args.fetch_top, requested_engine)
    return {
        "ok": True,
        "command": "route",
        "query": args.query,
        "route": {
            "requested_mode": args.mode,
            "requested_engine": requested_engine,
            "resolved_engine": route["engine"],
            "exa_mode": route["exa_mode"],
            "grok_mode": route["grok_mode"],
            "fallback_search_enabled": requested_engine == "auto",
            "reason": route["reason"],
        },
    }


def _fetch_command(args: argparse.Namespace, config: dict[str, Any]) -> dict[str, Any]:
    started = time.time()
    fetch_cfg = _fetch_config(config, args)
    result = _fetch_url(args.url, fetch_cfg, float(args.timeout), args.max_chars)
    result["command"] = "fetch"
    result["elapsed_ms"] = int((time.time() - started) * 1000)
    return result


def _download_command(args: argparse.Namespace) -> dict[str, Any]:
    started = time.time()
    result = _download_pdf(
        args.url,
        output=args.output,
        timeout=float(args.timeout),
        overwrite=bool(args.overwrite),
    )
    result["command"] = "download"
    result["elapsed_ms"] = int((time.time() - started) * 1000)
    return result


def _map_command(args: argparse.Namespace, config: dict[str, Any]) -> dict[str, Any]:
    started = time.time()
    fetch_cfg = _fetch_config(config, args)
    result = _map_site(
        args.url,
        instructions=args.instructions,
        max_depth=args.max_depth,
        max_breadth=args.max_breadth,
        limit=args.limit,
        timeout=args.timeout,
        fetch_cfg=fetch_cfg,
    )
    result["command"] = "map"
    result["elapsed_ms"] = int((time.time() - started) * 1000)
    return result


def _doctor_command(config: dict[str, Any], args: argparse.Namespace, config_paths: list[str], primary_config_path: str) -> dict[str, Any]:
    paths = _tool_paths()
    fetch_cfg = _fetch_config(config, args)
    exa_cfg = _backend_section(config, "exa")
    grok_cfg = _backend_section(config, "grok")
    return {
        "ok": True,
        "command": "doctor",
        "config_path": primary_config_path,
        "config_paths": config_paths,
        "paths": {
            "exa_script": str(paths["exa"]),
            "exa_exists": paths["exa"].exists(),
            "grok_script": str(paths["grok"]),
            "grok_exists": paths["grok"].exists(),
        },
        "backends": {
            "exa_profiles": len(exa_cfg.get("profiles") or []) if isinstance(exa_cfg.get("profiles"), list) else 0,
            "exa_base_url": str(exa_cfg.get("base_url") or ""),
            "grok_profiles": len(grok_cfg.get("profiles") or []) if isinstance(grok_cfg.get("profiles"), list) else 0,
            "grok_base_url": str(grok_cfg.get("base_url") or ""),
            "grok_model": str(grok_cfg.get("model") or ""),
        },
        "crawler": {
            "tavily_base_url": fetch_cfg["tavily_base_url"],
            "tavily_api_key": _mask_secret(fetch_cfg["tavily_api_key"]),
            "tavily_ready": bool(fetch_cfg["tavily_api_key"]),
            "firecrawl_base_url": fetch_cfg["firecrawl_base_url"],
            "firecrawl_api_key": _mask_secret(fetch_cfg["firecrawl_api_key"]),
            "firecrawl_ready": bool(fetch_cfg["firecrawl_api_key"]),
        },
        "defaults": _defaults(config),
    }

def _emit(data: dict[str, Any], *, plain: bool, urls_only: bool) -> int:
    if urls_only:
        seen: set[str] = set()
        if data.get("command") in {"fetch", "download"}:
            url = _normalize_url(data.get("url"))
            if url:
                print(url)
            return 0
        for item in data.get("sources", []) or []:
            url = _normalize_url(item.get("url"))
            if url and url not in seen:
                seen.add(url)
                print(url)
        for item in data.get("fetched", []) or []:
            url = _normalize_url(item.get("url"))
            if url and url not in seen:
                seen.add(url)
                print(url)
        return 0

    if plain:
        command = data.get("command")
        if command == "route":
            route = data.get("route") or {}
            print(f"Requested engine: {route.get('requested_engine', 'auto')}")
            print(f"Resolved engine: {route.get('resolved_engine', '')}")
            if route.get("exa_mode"):
                print(f"Exa mode: {route.get('exa_mode', '')}")
            if route.get("grok_mode"):
                print(f"Grok mode: {route.get('grok_mode', '')}")
            print(f"Fallback search: {'enabled' if route.get('fallback_search_enabled') else 'disabled'}")
            print(f"Reason: {route.get('reason', '')}")
            return 0

        if command == "doctor":
            print(f"Config: {data.get('config_path', '')}")
            paths = data.get("paths") or {}
            crawler = data.get("crawler") or {}
            print(f"Exa script: {paths.get('exa_script', '')} | exists={paths.get('exa_exists', False)}")
            print(f"Grok script: {paths.get('grok_script', '')} | exists={paths.get('grok_exists', False)}")
            print(f"Tavily: ready={crawler.get('tavily_ready', False)} | {crawler.get('tavily_base_url', '')}")
            print(f"Firecrawl: ready={crawler.get('firecrawl_ready', False)} | {crawler.get('firecrawl_base_url', '')}")
            return 0

        if command == "fetch":
            if data.get("ok"):
                print(f"Provider: {data.get('provider', '')}")
                print()
                print(data.get("content", ""))
            else:
                print(f"ERROR: {data.get('error', 'fetch_failed')}")
            return 0

        if command == "download":
            if data.get("ok"):
                print(f"Saved: {data.get('output_path', '')}")
                print(f"URL: {data.get('final_url') or data.get('url') or ''}")
                print(f"Bytes: {data.get('bytes', 0)}")
                if data.get("content_type"):
                    print(f"Content-Type: {data.get('content_type', '')}")
            else:
                print(f"ERROR: {data.get('error', 'download_failed')}")
                if data.get("detail"):
                    print(data.get("detail"))
                if data.get("output_path"):
                    print(f"Output: {data.get('output_path')}")
            return 0

        if command == "map":
            if not data.get("ok"):
                print(f"ERROR: {data.get('error', 'map_failed')}")
                if data.get("detail"):
                    print(data.get("detail"))
                return 0
            print(f"Base URL: {data.get('base_url', '')}")
            for idx, item in enumerate(data.get("results", [])[:20], start=1):
                print(f"[{idx}] {item}")
            return 0

        route = data.get("route") or {}
        print(f"Requested engine: {route.get('requested_engine', 'auto')}")
        print(f"Resolved engine: {route.get('resolved_engine', '')}")
        if route.get("exa_mode"):
            print(f"Exa mode: {route.get('exa_mode', '')}")
        if route.get("grok_mode"):
            print(f"Grok mode: {route.get('grok_mode', '')}")
        print(f"Fallback search: {'enabled' if route.get('fallback_search_enabled') else 'disabled'}")
        print(f"Reason: {route.get('reason', '')}")
        summary = str(data.get("summary") or "").strip()
        if summary:
            print()
            print(summary)
        sources = data.get("sources") or []
        if sources:
            print()
            print("Sources:")
            for idx, item in enumerate(sources[:10], start=1):
                print(f"[{idx}] {item.get('title') or ''}")
                print(f"URL: {item.get('url') or ''}")
                if item.get("origin"):
                    print(f"Origin: {item.get('origin')}")
                if item.get("snippet"):
                    print(f"Snippet: {_shorten(str(item.get('snippet')), 220)}")
                print()
        fetched = data.get("fetched") or []
        if fetched:
            print("Fetched:")
            for idx, item in enumerate(fetched, start=1):
                status = "ok" if item.get("ok") else "fail"
                print(f"[{idx}] {status} | {item.get('provider', '')} | {item.get('url', '')}")
                if item.get("ok") and item.get("content"):
                    print(_shorten(str(item.get("content")), 400))
                elif item.get("error"):
                    print(item.get("error"))
                print()
        return 0

    payload = json.dumps(data, ensure_ascii=False, indent=2)
    try:
        print(payload)
    except UnicodeEncodeError:
        print(json.dumps(data, ensure_ascii=True, indent=2))
    return 0


def _add_output_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--plain", action="store_true", help="Human-readable output")
    parser.add_argument("--urls", action="store_true", help="Print URLs only")


def _add_search_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--query", required=True, help="Search query")
    parser.add_argument(
        "--engine",
        "--tool",
        dest="engine",
        choices=list(SEARCH_ENGINES),
        default="auto",
        help="Explicit search backend; use auto to keep heuristic routing",
    )
    parser.add_argument(
        "--mode",
        choices=["auto", "source", "docs", "news", "social", "research", "docs-compare", "hybrid"],
        default="auto",
        help="Routing mode",
    )
    parser.add_argument("--num", type=int, default=0, help="Number of search results")
    parser.add_argument("--include-domains", default="", help="Comma-separated domain allowlist")
    parser.add_argument("--exclude-domains", default="", help="Comma-separated domain denylist")
    parser.add_argument("--start-date", default="", help="ISO date filter forwarded to Exa")
    parser.add_argument("--fetch-top", type=int, default=0, help="Fetch top N URLs after search")
    parser.add_argument("--fetch-concurrency", type=int, default=0, help="Concurrent fetch workers")
    parser.add_argument("--fetch-max-chars", type=int, default=0, help="Max characters to keep per fetched page")
    parser.add_argument("--fetch-timeout", type=float, default=60.0, help="Fetch timeout in seconds")
    parser.add_argument("--exa-text", action="store_true", help="Request Exa full text when using Exa search mode")
    parser.add_argument("--exa-highlights", action="store_true", help="Request Exa highlights when using Exa search mode")
    parser.add_argument("--exa-profile", default="", help="Forwarded Exa profile id")
    parser.add_argument("--grok-profile", default="", help="Forwarded Grok profile id")
    parser.add_argument("--ignore-cooldown", action="store_true", help="Forwarded Grok cooldown override")
    parser.add_argument("--tavily-api-key", default="", help="Override Tavily API key for fetch or map")
    parser.add_argument("--firecrawl-api-key", default="", help="Override Firecrawl API key for fetch")

def main() -> int:
    parser = argparse.ArgumentParser(description="Unified search CLI over Exa, Grok, Tavily, and Firecrawl")
    parser.add_argument("--config", default="", help="Path to wrapper config JSON")
    subparsers = parser.add_subparsers(dest="command", required=True)

    route_parser = subparsers.add_parser("route", help="Resolve the best backend before spending tokens")
    route_parser.add_argument("--query", required=True, help="Search query")
    route_parser.add_argument(
        "--engine",
        "--tool",
        dest="engine",
        choices=list(SEARCH_ENGINES),
        default="auto",
        help="Explicit search backend; use auto to keep heuristic routing",
    )
    route_parser.add_argument(
        "--mode",
        choices=["auto", "source", "docs", "news", "social", "research", "docs-compare", "hybrid"],
        default="auto",
        help="Routing mode",
    )
    route_parser.add_argument("--include-domains", default="", help="Comma-separated domain allowlist")
    route_parser.add_argument("--fetch-top", type=int, default=0, help="Assumed fetch count for route planning")
    _add_output_flags(route_parser)

    search_parser = subparsers.add_parser("search", help="Run routed search")
    _add_search_flags(search_parser)
    _add_output_flags(search_parser)

    crawl_parser = subparsers.add_parser("crawl", help="Run routed search and fetch top pages")
    _add_search_flags(crawl_parser)
    _add_output_flags(crawl_parser)

    fetch_parser = subparsers.add_parser("fetch", help="Fetch a single page")
    fetch_parser.add_argument("--url", required=True, help="Target URL")
    fetch_parser.add_argument("--timeout", type=float, default=60.0, help="Fetch timeout in seconds")
    fetch_parser.add_argument("--max-chars", type=int, default=4000, help="Max characters to keep")
    fetch_parser.add_argument("--tavily-api-key", default="", help="Override Tavily API key")
    fetch_parser.add_argument("--firecrawl-api-key", default="", help="Override Firecrawl API key")
    _add_output_flags(fetch_parser)

    download_parser = subparsers.add_parser("download", help="Download a PDF file to disk")
    download_parser.add_argument("--url", required=True, help="Target PDF URL or arXiv abs URL")
    download_parser.add_argument("--output", default="", help="Output file path; defaults to an inferred PDF filename")
    download_parser.add_argument("--timeout", type=float, default=120.0, help="Download timeout in seconds")
    download_parser.add_argument("--overwrite", action="store_true", help="Overwrite the output file if it already exists")
    _add_output_flags(download_parser)

    map_parser = subparsers.add_parser("map", help="Map a site using Tavily")
    map_parser.add_argument("--url", required=True, help="Base URL")
    map_parser.add_argument("--instructions", default="", help="Optional crawl instructions")
    map_parser.add_argument("--max-depth", type=int, default=1, help="Traversal depth")
    map_parser.add_argument("--max-breadth", type=int, default=20, help="Links per page")
    map_parser.add_argument("--limit", type=int, default=50, help="Total page limit")
    map_parser.add_argument("--timeout", type=int, default=150, help="Map timeout in seconds")
    map_parser.add_argument("--tavily-api-key", default="", help="Override Tavily API key")
    _add_output_flags(map_parser)

    doctor_parser = subparsers.add_parser("doctor", help="Show wrapper setup and crawler readiness")
    doctor_parser.add_argument("--tavily-api-key", default="", help="Override Tavily API key")
    doctor_parser.add_argument("--firecrawl-api-key", default="", help="Override Firecrawl API key")
    _add_output_flags(doctor_parser)

    args = parser.parse_args()

    try:
        config, config_paths, primary_config_path = _resolve_config(args.config)
    except Exception as exc:
        return _emit(
            {
                "ok": False,
                "error": "invalid_config",
                "detail": str(exc),
            },
            plain=getattr(args, "plain", False),
            urls_only=getattr(args, "urls", False),
        )

    if args.command == "route":
        data = _route_command(args)
    elif args.command == "search":
        data = _search_command(args, config, crawl_default=False)
    elif args.command == "crawl":
        data = _search_command(args, config, crawl_default=True)
    elif args.command == "fetch":
        data = _fetch_command(args, config)
    elif args.command == "download":
        data = _download_command(args)
    elif args.command == "map":
        data = _map_command(args, config)
    else:
        data = _doctor_command(config, args, config_paths, primary_config_path)

    return _emit(data, plain=getattr(args, "plain", False), urls_only=getattr(args, "urls", False))


if __name__ == "__main__":
    raise SystemExit(main())
