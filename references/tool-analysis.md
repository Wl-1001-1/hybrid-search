# Tool Analysis

## Tool Choice Guidance

Prefer explicit tool or mode choice over auto routing.

`route`, `search`, and `crawl` expose `--engine` (alias `--tool`) so the model can pin `exa`, `grok`, `hybrid`, `tavily`, or `firecrawl` directly. Only `--engine auto` keeps heuristic routing and fallback search.

Use the wrapper as a single entry point, but let the model choose the tool based on the user's intent:
- Exa for source purity, official docs, API references, pricing, and strong domain filters
- Grok for freshness, broad synthesis, community discussion, and official-vs-community comparison
- Tavily fetch for direct page extraction
- Tavily map for site discovery before targeted crawling
- Firecrawl as the fallback scrape path when direct extraction fails
- Crawl when the user needs both search results and fetched page bodies
- Route only when the request is genuinely ambiguous

## 1. `exa-search`

Best for:
- official docs
- API refs
- pricing pages
- company pages
- source-first retrieval with low noise
- domain-constrained lookup

Strengths:
- source-first retrieval with stable JSON output
- domain include and exclude filters
- optional extracted text and highlights
- multi-key failover behavior

Weak points:
- not ideal for freshness-heavy synthesis
- no direct page fetch, site map, or crawler fallback on its own
- the original `docs` subcommand is product-specific by default, so the wrapper prefers explicit domain filters instead

Wrapper usage:
- `search --engine exa`
- `search --mode source`
- `search --mode docs`
- `crawl --mode source`

## 2. `grok-search`

Best for:
- latest updates
- broad synthesis across live sources
- community discussion
- discourse-heavy questions
- official-vs-community comparison

Strengths:
- better freshness and discourse coverage
- clear mode split: `news`, `social`, `research`, `docs-compare`
- multi-profile failover plus cooldown state
- stronger summarization and comparison behavior than Exa

Weak points:
- source quality depends more on model behavior
- less precise than Exa for official-doc lookup
- no direct fetch or sitemap layer on its own

Wrapper usage:
- `search --engine grok`
- `search --mode news`
- `search --mode social`
- `search --mode research`
- `search --mode docs-compare`
- `crawl --mode news`

## 3. `tavily` and `firecrawl`

Best for:
- explicit Tavily or Firecrawl search when you want to pin that backend
- direct page extraction after you already know the URL
- site structure discovery before targeted crawling
- fallback scraping when a page is hard to capture cleanly

Strengths:
- Tavily extract is a fast first fetch path
- Tavily map is useful for docs-site discovery
- Firecrawl is a stronger scrape fallback for harder pages

Weak points:
- not the primary source-first or synthesis layer
- best used after explicit tool choice, not as the first answer for every query

Wrapper usage:
- `search --engine tavily`
- `search --engine firecrawl`
- `fetch`
- `map`
- automatic fallback inside `fetch` and `crawl` when `--engine auto`

## Practical Rule Of Thumb

Use these defaults unless the user clearly wants something else:
- official docs or domain-constrained lookup: Exa
- what changed or what is happening now: Grok news
- what people are saying: Grok social
- compare official docs with community interpretation: docs-compare
- search plus immediate page capture: crawl with an explicit mode
- direct URL capture: fetch
- docs-site discovery: map
