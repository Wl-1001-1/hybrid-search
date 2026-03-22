# Query Recipes

## Preferred Style

Prefer explicit tool or mode choice.

`route`, `search`, and `crawl` support `--engine` (alias `--tool`): `auto`, `exa`, `grok`, `hybrid`, `tavily`, `firecrawl`.

Use `route` only when the request is genuinely ambiguous and you want the built-in heuristic as a fallback.

## Exa: explicit backend pin

```bash
python scripts/hybrid_search.py search \
  --engine exa \
  --mode docs \
  --query "OpenAI Responses API docs" \
  --include-domains platform.openai.com \
  --plain
```

## Exa: official docs or API params

```bash
python scripts/hybrid_search.py search \
  --mode source \
  --query "OpenAI Responses API tools" \
  --include-domains platform.openai.com \
  --plain
```

## Exa: source-first lookup with extracted text

```bash
python scripts/hybrid_search.py search \
  --mode source \
  --query "OpenAI Responses API function calling" \
  --include-domains platform.openai.com \
  --exa-highlights \
  --plain
```

## Grok: fresh updates

```bash
python scripts/hybrid_search.py search \
  --mode news \
  --query "latest OpenAI model updates" \
  --plain
```

## Grok: community discussion

```bash
python scripts/hybrid_search.py search \
  --mode social \
  --query "What are people saying about OpenAI Responses API?" \
  --plain
```

## Grok: broad research synthesis

```bash
python scripts/hybrid_search.py search \
  --mode research \
  --query "Summarize the current landscape of OpenAI agent tooling" \
  --plain
```

## Grok plus Exa: official docs vs community interpretation

```bash
python scripts/hybrid_search.py search \
  --mode docs-compare \
  --query "Compare OpenAI official docs and community discussion on tool calling" \
  --include-domains platform.openai.com \
  --plain
```

## Search and fetch top pages after source-first lookup

```bash
python scripts/hybrid_search.py crawl \
  --mode source \
  --query "OpenAI Responses API tools" \
  --include-domains platform.openai.com \
  --fetch-top 3 \
  --plain
```

## Search and fetch top pages after freshness-first lookup

```bash
python scripts/hybrid_search.py crawl \
  --mode news \
  --query "latest OpenAI model updates" \
  --fetch-top 2 \
  --plain
```

## Tavily: explicit backend pin

```bash
python scripts/hybrid_search.py search \
  --engine tavily \
  --query "OpenAI Responses API tools" \
  --plain
```

## Firecrawl: explicit backend pin

```bash
python scripts/hybrid_search.py search \
  --engine firecrawl \
  --query "OpenAI Responses API tools" \
  --plain
```

## Direct fetch

```bash
python scripts/hybrid_search.py fetch \
  --url "https://platform.openai.com/docs/api-reference/responses"
```

## Download a PDF file

```bash
python scripts/hybrid_search.py download \
  --url "https://arxiv.org/abs/1706.03762" \
  --output attention-is-all-you-need.pdf \
  --plain
```

## Map a docs site

```bash
python scripts/hybrid_search.py map \
  --url "https://platform.openai.com/docs" \
  --max-depth 2 \
  --limit 100
```

## Route only when the request is ambiguous

```bash
python scripts/hybrid_search.py route --query "OpenAI Responses API docs"
```

## Diagnostics

```bash
python scripts/hybrid_search.py doctor
```

