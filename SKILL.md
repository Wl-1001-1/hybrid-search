---
name: hybrid-search
description: Unified CLI for fast, accurate web search and rapid content crawling. Use when you want the model to choose between Exa source-first retrieval, Grok freshness-first synthesis, Tavily page extraction or site mapping, and Firecrawl fallback scraping based on the user's intent.
---

# Hybrid Search

Use this skill when the user wants one CLI entry point for:
- official docs, API references, pricing pages, or source-first lookup
- breaking updates, community discussion, or freshness-sensitive research
- quick page extraction after search
- site mapping before targeted crawling

This skill is self-contained. The Exa backend, Grok backend, and Tavily or Firecrawl fetch logic all live inside this skill folder.

## Preferred Use

Prefer explicit tool choice over `search --mode auto`.

`route`, `search`, and `crawl` expose `--engine` (alias `--tool`) with: `auto`, `exa`, `grok`, `hybrid`, `tavily`, `firecrawl`.

Let the model choose the tool or explicit mode based on the request:
- use Exa-oriented search when the user wants official docs, API params, pricing pages, or low-noise source retrieval
- use Grok-oriented search when the user wants latest updates, broad synthesis, community discussion, or official-vs-community comparison
- use `crawl` when search should immediately fetch the top pages as content
- use `fetch` for a direct URL
- use `download` when the user needs the PDF file saved to disk
- use `map` before crawling a docs site or large knowledge base
- use `route` only when the request is genuinely ambiguous and you intentionally want the built-in heuristic

## Tool Characteristics

### Exa

Use `python scripts/hybrid_search.py search --engine exa ...`, `--mode source ...`, or `--mode docs ...`.

Best for:
- official docs
- API references
- pricing pages
- company pages
- domain-restricted source lookup
- low-noise retrieval before quoting or crawling

Strengths:
- cleaner source-first retrieval
- domain include and exclude filters
- optional extracted text and highlights
- better fit for citation-oriented lookup

Weak points:
- not ideal for breaking updates or discourse-heavy research
- weaker than Grok for freshness-sensitive synthesis

### Grok

Use `python scripts/hybrid_search.py search --engine grok ...`, `--mode news ...`, `--mode social ...`, `--mode research ...`, or `--mode docs-compare ...`.

Best for:
- latest updates
- recent product changes
- community discussion
- broad synthesis across multiple live sources
- comparing official docs with community interpretation

Strengths:
- better freshness and discourse coverage
- stronger at summarization and comparison
- useful when the user asks what changed, what people are saying, or what the current consensus is

Weak points:
- source quality depends more on model behavior
- usually less precise than Exa for official-doc lookup

### Tavily Search

Use `python scripts/hybrid_search.py search --engine tavily ...`.

Best for:
- explicit Tavily-backed search
- quick broad search before Tavily-based page extraction
- cases where you want the wrapper to stay on Tavily instead of auto routing

Strengths:
- direct access to Tavily search from the unified CLI
- useful when the next step is Tavily extract or Tavily map

Weak points:
- usually less source-pure than Exa for official-doc lookup
- usually less synthesized than Grok for research-heavy questions

### Firecrawl Search

Use `python scripts/hybrid_search.py search --engine firecrawl ...`.

Best for:
- explicit Firecrawl-backed search
- cases where you want to test or pin Firecrawl search behavior directly

Strengths:
- direct access to Firecrawl search from the unified CLI

Weak points:
- not as source-oriented as Exa
- not as synthesis-oriented as Grok

### Tavily Fetch

Use `python scripts/hybrid_search.py fetch --url ...`.

Best for:
- extracting a single page quickly
- converting docs pages into readable markdown
- follow-up page capture after search

Strengths:
- fast direct page extraction
- good default first fetch path

Weak points:
- may fail on harder rendering cases

### Tavily Map

Use `python scripts/hybrid_search.py map --url ...`.

Best for:
- discovering a docs site structure
- finding likely pages before targeted crawling
- scoping a large documentation tree

### Firecrawl Fallback

Use `fetch` normally and let the wrapper fall back when needed.

Best for:
- pages that Tavily extract cannot capture cleanly
- harder pages that need a stronger scrape fallback

### Crawl

Use `python scripts/hybrid_search.py crawl --mode <explicit-mode> ...` when you want search plus immediate page extraction.

Good examples:
- `crawl --mode source` for official docs plus top-page content
- `crawl --mode news` for freshness-sensitive lookup plus top-page content
- `crawl --mode docs-compare` when you want both official and community-oriented follow-up pages

## Quick Start

Prefer explicit mode selection:

```bash
python scripts/hybrid_search.py search --engine exa --mode docs --query "OpenAI Responses API docs" --include-domains platform.openai.com
python scripts/hybrid_search.py search --engine grok --mode news --query "latest OpenAI model updates" --plain
python scripts/hybrid_search.py search --engine tavily --query "OpenAI Responses API tools" --plain
python scripts/hybrid_search.py search --mode social --query "What are people saying about OpenAI Responses API?" --plain
python scripts/hybrid_search.py search --mode docs-compare --query "Compare OpenAI official docs and community discussion on tool calling" --include-domains platform.openai.com
python scripts/hybrid_search.py crawl --mode source --query "OpenAI Responses API tools" --include-domains platform.openai.com --fetch-top 3
python scripts/hybrid_search.py fetch --url "https://platform.openai.com/docs"
python scripts/hybrid_search.py download --url "https://arxiv.org/abs/1706.03762" --output attention-is-all-you-need.pdf
python scripts/hybrid_search.py map --url "https://platform.openai.com/docs" --max-depth 2
python scripts/hybrid_search.py doctor
```

Use `route` only as a fallback when the request is ambiguous:

```bash
python scripts/hybrid_search.py route --query "OpenAI Responses API docs"
```

## Workflow

1. Choose the tool or explicit mode from the tool characteristics above, and pin the backend with `--engine` when you want an explicit search tool.
2. Use `search` when the user mainly needs links, source summaries, or a current synthesis.
3. Use `crawl --mode ...` when the user needs both search results and fetched page bodies.
4. Use `fetch` for a direct URL when you want extracted text.
5. Use `download` when you need the PDF file saved to disk.
6. Use `map` before targeted crawling on a large docs site.
7. Use `doctor` when config and crawler setup need checking.

## Files

Local scripts:
- `scripts/exa_search.py`
- `scripts/grok_search.py`
- `scripts/hybrid_search.py`

Config files:
- `config.example.json`: merged template for Exa, Grok, Tavily, Firecrawl, and wrapper defaults
- `config.json`: your real config copied from the example

## Config

Use a single merged config file.

1. Copy `config.example.json` to `config.json`
2. Fill the `exa`, `grok`, `tavily`, and `firecrawl` sections as needed
3. Leave unused providers empty if you do not want to enable them yet

Use `references/tool-analysis.md` for the capability breakdown and `references/query-recipes.md` for command patterns.

