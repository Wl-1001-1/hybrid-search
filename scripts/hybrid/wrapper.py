#!/usr/bin/env python3

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
import time
from typing import Any

from hybrid.common import (
    SEARCH_ENGINES,
    _backend_section,
    _configure_stdio_utf8,
    _defaults,
    _fetch_config,
    _mask_secret,
    _normalize_csv,
    _normalize_url,
    _prepare_backend_config,
    _resolve_config,
    _safe_print,
    _shorten,
    _tool_paths,
)
from hybrid.fetching import (
    _call_firecrawl_search,
    _call_tavily_search,
    _download_pdf,
    _fallback_search,
    _fetch_url,
    _map_site,
    _normalize_firecrawl_search_sources,
    _normalize_tavily_search_sources,
    _source_summary,
)
from hybrid.routing import _classify_route


print = _safe_print


def _run_json_command(command: list[str]) -> dict[str, Any]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            check=False,
            env=env,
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


def _build_exa_command(
    args: argparse.Namespace,
    route: dict[str, Any],
    paths: dict[str, Any],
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
    paths: dict[str, Any],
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


def _format_engine_usage(engine_usage: dict[str, int]) -> str:
    ordered = ["exa", "grok", "tavily", "firecrawl"]
    parts = [f"{name}:{engine_usage[name]}" for name in ordered if engine_usage.get(name)]
    return ";".join(parts)


def _new_engine_usage() -> dict[str, int]:
    return {
        "exa": 0,
        "grok": 0,
        "tavily": 0,
        "firecrawl": 0,
    }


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
    engine_usage = _new_engine_usage()

    def run_exa() -> dict[str, Any]:
        engine_usage["exa"] += 1
        if not paths["exa"].exists():
            return {"ok": False, "error": "missing_exa_script", "detail": str(paths["exa"])}
        return _run_json_command(_build_exa_command(args, route, paths, config, num_results))

    def run_grok() -> dict[str, Any]:
        engine_usage["grok"] += 1
        if not paths["grok"].exists():
            return {"ok": False, "error": "missing_grok_script", "detail": str(paths["grok"])}
        return _run_json_command(_build_grok_command(args, route, paths, config))

    def run_tavily_search() -> dict[str, Any]:
        engine_usage["tavily"] += 1
        return _call_tavily_search(args.query, fetch_cfg, num_results, include_domains, float(args.fetch_timeout))

    def run_firecrawl_search() -> dict[str, Any]:
        engine_usage["firecrawl"] += 1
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
        if fallback_data.get("provider") == "tavily-search":
            engine_usage["tavily"] += 1
        elif fallback_data.get("provider") == "firecrawl-search":
            engine_usage["tavily"] += 1
            engine_usage["firecrawl"] += 1
        elif fallback_data.get("tavily") is not None:
            engine_usage["tavily"] += 1
            if fallback_data.get("firecrawl") is not None:
                engine_usage["firecrawl"] += 1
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
        "engineUsage": engine_usage,
        "engineUsageSummary": _format_engine_usage(engine_usage),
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
        "engineUsage": _new_engine_usage(),
        "engineUsageSummary": "",
    }


def _fetch_command(args: argparse.Namespace, config: dict[str, Any]) -> dict[str, Any]:
    started = time.time()
    fetch_cfg = _fetch_config(config, args)
    engine_usage = _new_engine_usage()
    engine_usage["tavily"] += 1
    result = _fetch_url(args.url, fetch_cfg, float(args.timeout), args.max_chars)
    if result.get("fallbackFrom") or "firecrawl" in (result.get("attempted") or []):
        engine_usage["firecrawl"] += 1
    result["command"] = "fetch"
    result["engineUsage"] = engine_usage
    result["engineUsageSummary"] = _format_engine_usage(engine_usage)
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
    result["engineUsage"] = _new_engine_usage()
    result["engineUsageSummary"] = ""
    result["elapsed_ms"] = int((time.time() - started) * 1000)
    return result


def _map_command(args: argparse.Namespace, config: dict[str, Any]) -> dict[str, Any]:
    started = time.time()
    fetch_cfg = _fetch_config(config, args)
    engine_usage = _new_engine_usage()
    engine_usage["tavily"] += 1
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
    result["engineUsage"] = engine_usage
    result["engineUsageSummary"] = _format_engine_usage(engine_usage)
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
        "engineUsage": _new_engine_usage(),
        "engineUsageSummary": "",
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
            usage_summary = data.get("engineUsageSummary") or _format_engine_usage(data.get("engineUsage") or {})
            if usage_summary:
                print(f"Usage: {usage_summary}")
            return 0

        if command == "doctor":
            print(f"Config: {data.get('config_path', '')}")
            paths = data.get("paths") or {}
            crawler = data.get("crawler") or {}
            print(f"Exa script: {paths.get('exa_script', '')} | exists={paths.get('exa_exists', False)}")
            print(f"Grok script: {paths.get('grok_script', '')} | exists={paths.get('grok_exists', False)}")
            print(f"Tavily: ready={crawler.get('tavily_ready', False)} | {crawler.get('tavily_base_url', '')}")
            print(f"Firecrawl: ready={crawler.get('firecrawl_ready', False)} | {crawler.get('firecrawl_base_url', '')}")
            usage_summary = data.get("engineUsageSummary") or _format_engine_usage(data.get("engineUsage") or {})
            if usage_summary:
                print(f"Usage: {usage_summary}")
            return 0

        if command == "fetch":
            if data.get("ok"):
                print(f"Provider: {data.get('provider', '')}")
                print()
                print(data.get("content", ""))
            else:
                print(f"ERROR: {data.get('error', 'fetch_failed')}")
            usage_summary = data.get("engineUsageSummary") or _format_engine_usage(data.get("engineUsage") or {})
            if usage_summary:
                print()
                print(f"Usage: {usage_summary}")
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
            usage_summary = data.get("engineUsageSummary") or _format_engine_usage(data.get("engineUsage") or {})
            if usage_summary:
                print()
                print(f"Usage: {usage_summary}")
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
            usage_summary = data.get("engineUsageSummary") or _format_engine_usage(data.get("engineUsage") or {})
            if usage_summary:
                print()
                print(f"Usage: {usage_summary}")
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
        usage_summary = data.get("engineUsageSummary") or _format_engine_usage(data.get("engineUsage") or {})
        if usage_summary:
            print()
            print(f"Usage: {usage_summary}")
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
    _configure_stdio_utf8()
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
