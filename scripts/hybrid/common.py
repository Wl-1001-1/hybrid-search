from __future__ import annotations

import argparse
import builtins
import json
import os
import sys
import urllib.parse
from pathlib import Path
from typing import Any


DEFAULT_TAVILY_URL = "https://api.tavily.com"
DEFAULT_FIRECRAWL_URL = "https://api.firecrawl.dev/v2"
SEARCH_ENGINES = ("auto", "exa", "grok", "hybrid", "tavily", "firecrawl")


def _configure_stdio_utf8() -> None:
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")
            except Exception:
                pass


def _decode_bytes(raw: bytes, *, preferred: str = "utf-8") -> str:
    try:
        return raw.decode(preferred)
    except UnicodeDecodeError:
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return raw.decode(preferred, errors="backslashreplace")


def _safe_print(*values: Any, sep: str = " ", end: str = "\n", file: Any = None, flush: bool = False) -> None:
    target = file or sys.stdout
    try:
        builtins.print(*values, sep=sep, end=end, file=target, flush=flush)
    except UnicodeEncodeError:
        text = sep.join("" if value is None else str(value) for value in values)
        encoding = getattr(target, "encoding", None) or "utf-8"
        safe_text = text.encode(encoding, errors="backslashreplace").decode(encoding)
        builtins.print(safe_text, end=end, file=target, flush=flush)

def _skill_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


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


def _shorten(text: str | None, limit: int = 240) -> str:
    if not text:
        return ""
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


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
