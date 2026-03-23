from __future__ import annotations

from typing import Any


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


def _contains_any(text: str, keywords: set[str]) -> bool:
    lowered = text.lower()
    return any(keyword in lowered for keyword in keywords)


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
