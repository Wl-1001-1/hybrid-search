# Hybrid Search

一个混合 Web 搜索技能工具，把 Exa、Grok、Tavily 和 Firecrawl 统一到一套命令接口之下。

`Hybrid Search` 有两种使用方式：

- 作为独立的 Python CLI，用于 Web 搜索、网页抓取、站点映射，以及“搜索后继续抓取”的工作流
- 作为 Codex/Claude Code skill，放入本地 skills 目录后直接使用

## 项目为什么存在

现在生态里已经有不少不错的构件，但大多是按 provider 分散的，或者更偏向重型服务端 / MCP 集成形态。

这个项目聚焦的是一个更窄、更实用的目标：

- 一个统一入口
- 一个合并后的配置文件
- 在需要高精度时做 source-first 搜索
- 在需要最新信息时做 freshness-first 搜索
- 当搜索不够用时，直接抓取页面和做站点映射
- 本地即可轻量运行，不需要先启动一个 MCP 服务

## 核心特性

- 统一 CLI：`route`、`search`、`crawl`、`fetch`、`download`、`map`、`doctor`
- 多引擎路由：
  - Exa 负责官方文档、API 参考、价格页以及 source-first 检索
  - Grok 负责时效性、新闻、社区讨论和研究型综合
  - 混合模式用于“既要来源又要综合”或“搜索后立刻抓取”的场景
- 单一合并配置：
  - `config.example.json` 作为公开模板
  - `config.json` 存放本地密钥和真实端点
- 内置抓取回退链路：
  - Tavily 用于页面提取和站点映射
  - Firecrawl 作为抓取回退 provider
- 可独立使用：
  - 纯 Python 脚本
  - 不依赖 MCP 服务
  - 同时仍可作为 skill 使用
- 运行层面的实用能力：
  - `doctor` 诊断命令
  - Exa 多 key failover
  - Grok 多 profile failover 与 cooldown 状态控制
  - 在 `runtime/` 下自动生成后端运行配置

## 与相关项目的区别

这个项目受以下仓库启发，但并不是它们的简单复制：

- [`jikssha/openclaw-dae-skills`](https://github.com/jikssha/openclaw-dae-skills)
- [`GuDaStudio/GrokSearch` 的 `grok-with-tavily` 分支](https://github.com/GuDaStudio/GrokSearch/tree/grok-with-tavily)

### 对比

| 项目                                   | 主要形态                   | 擅长点                                                                                    | `hybrid-search` 的变化                                                                                       |
| -------------------------------------- | -------------------------- | ----------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| `openclaw-dae-skills`                | skill 集合                 | Exa 和 Grok skill 拆分清晰、偏 skill 场景、provider 分工明确                              | 把 Exa 和 Grok 收口成一个独立 CLI，增加统一路由、合并配置、直接 `fetch` / `map`，更适合 shell-first 工作流 |
| `GrokSearch`（`grok-with-tavily`） | 偏 MCP / 服务化研究系统    | Tavily 和 Firecrawl 集成、抓取能力、规划思路、缓存和更完整的服务结构                      | 保留抓取价值，但把整体形态压缩为本地脚本 + 单一 CLI，直接可用，部署更轻                                        |
| `hybrid-search`                      | 独立 CLI，同时可作为 skill | 统一体验、单一配置、上手快、同时覆盖 source-first / freshness-first / fetch / map / crawl | 不试图替代完整的 MCP 服务或复杂规划系统，而是优先服务本地终端和脚本工作流                                      |

## 项目结构

```text
hybrid-search/
├─ README.md
├─ SKILL.md
├─ config.example.json
├─ agents/
│  └─ openai.yaml
├─ references/
│  ├─ query-recipes.md
│  └─ tool-analysis.md
└─ scripts/
   ├─ hybrid_search.py
   ├─ exa_search.py
   └─ grok_search.py
```

## 环境要求

- Python 3.10+
- `requests`
- 你实际启用的 provider 对应的 API 访问能力：
  - Exa
  - Grok-compatible endpoint
  - Tavily
  - Firecrawl

安装依赖：

```bash
pip install -r requirements.txt
```

或手动安装：

```bash
pip install requests
```

## 快速开始

### 1. 克隆仓库

```bash
git clone https://github.com/Wl-1001/hybrid-search.git
cd hybrid-search
```

### 2. 创建本地配置

Windows PowerShell：

```powershell
Copy-Item config.example.json config.json
```

macOS / Linux：

```bash
cp config.example.json config.json
```

然后编辑 `config.json`，填入你真正要启用的 provider 配置。

### 3. 检查配置是否生效

```bash
python scripts/hybrid_search.py doctor
```

## 配置说明

本项目使用一份合并后的配置文件：[`config.example.json`](./config.example.json)。

主要配置段：

- `exa`：Exa profiles、base URL、timeout
- `grok`：Grok profiles、base URL、model、timeout、cooldown
- `tavily`：Tavily API key 和 base URL
- `firecrawl`：Firecrawl API key 和 base URL
- `defaults`：结果数、抓取并发、最大字符数，以及 crawl 默认值

运行时配置查找顺序：

1. 显式传入的 `--config`
2. `~/.codex/config/hybrid-search.json`
3. 当前目录下的 `./config.json`

## CLI 命令

### 在真正消耗 tokens 前先判断路由

```bash
python scripts/hybrid_search.py route --query "OpenAI Responses API docs"
```

### 显式指定搜索引擎

`route`、`search`、`crawl` 现在支持 `--engine`（别名 `--tool`）。
可选值：`auto`、`exa`、`grok`、`hybrid`、`tavily`、`firecrawl`。

显式指定 `--engine` 后，wrapper 会遵从该选择。
只有 `auto` 才会启用内置 fallback search。

```bash
python scripts/hybrid_search.py search --engine exa --mode docs --query "OpenAI Responses API docs" --include-domains platform.openai.com --plain
python scripts/hybrid_search.py search --engine grok --mode news --query "latest OpenAI model updates" --plain
python scripts/hybrid_search.py search --engine tavily --query "OpenAI Responses API tools" --plain
```

### source-first 搜索

```bash
python scripts/hybrid_search.py search \
  --query "OpenAI Responses API tools" \
  --include-domains platform.openai.com \
  --plain
```

### freshness-first 搜索

```bash
python scripts/hybrid_search.py search \
  --mode news \
  --query "latest OpenAI model updates" \
  --plain
```

### 社区 / 讨论型搜索

```bash
python scripts/hybrid_search.py search \
  --mode social \
  --query "What are people saying about OpenAI Responses API?" \
  --plain
```

### 搜索后立刻抓取前几个页面

```bash
python scripts/hybrid_search.py crawl \
  --query "OpenAI Responses API tools" \
  --include-domains platform.openai.com \
  --fetch-top 3 \
  --plain
```

### 直接抓取单个页面

```bash
python scripts/hybrid_search.py fetch \
  --url "https://platform.openai.com/docs/api-reference/responses" \
  --plain
```

### 下载 PDF 到本地

```bash
python scripts/hybrid_search.py download \
  --url "https://arxiv.org/abs/1706.03762" \
  --output attention-is-all-you-need.pdf \
  --plain
```

### 在定向抓取前先做站点映射

```bash
python scripts/hybrid_search.py map \
  --url "https://platform.openai.com/docs" \
  --max-depth 2 \
  --limit 100 \
  --plain
```

### 诊断

```bash
python scripts/hybrid_search.py doctor
```

## 推荐：让模型按工具特点显式选择

如果你是在 AI agent / skill 场景里使用这个项目，推荐优先让模型按工具特点显式选择，而不是默认依赖 `search --mode auto`。

推荐选择方式：

- Exa：官方文档、API 参考、价格页、强 domain 限定、低噪声 source-first 检索
- Grok：最新更新、新闻、社区讨论、研究型综合、官方与社区对比
- `crawl --mode ...`：当搜索后还需要立即抓取前几个页面内容
- `fetch`：已知 URL，直接抓页面
- `download`：已知 PDF URL 或 arXiv `abs` 链接时，把 PDF 真正保存到本地
- `map`：需要先看文档站结构，再决定抓哪些页面
- `route`：只有在请求意图确实不明确时，才把它当作内置启发式后备方案

一句话理解：优先让模型显式选工具，`auto route` 只是兜底，不是首选。

## 路由逻辑

只有在 `--engine auto` 时，`search --mode auto` 才会使用一套显式、轻量的启发式规则：

- 官方文档、API 参考和强 domain 过滤优先走 Exa
- 最新、最近、新闻、实时变化类查询优先走 Grok
- 同时要求来源和综合、或“搜索 + 抓取”类请求走 hybrid
- 如果 Exa 或 Grok 不可用，wrapper 可以先回退到 Tavily search，再回退到 Firecrawl search

这里是有意保持轻量的。它的目标是低接入成本和可预测的 shell 使用体验，而不是替代一个完整的 planning 系统。

## 搜索逻辑流程图

下面这张图主要描述 `--engine auto` 的主链路。显式传入 `--engine exa|grok|hybrid|tavily|firecrawl` 时，会直接跳过启发式路由。

### 1. `search` / `crawl` 主链路

```mermaid
flowchart TD
    A[用户执行 search 或 crawl] --> B[解析参数和 config]
    B --> C{mode 是否显式指定}

    C -->|source / docs| D[走 Exa]
    C -->|news / social / research| E[走 Grok]
    C -->|docs-compare / hybrid| F[Exa 和 Grok 并发]
    C -->|auto| G[根据 query 和 include_domains 做启发式路由]

    G -->|docs official api pricing include_domains| D
    G -->|latest recent news update| E
    G -->|community compare fetch_top > 0| F
    G -->|都不明显| D

    D --> H[规范化 Exa sources]
    E --> I[规范化 Grok sources]
    F --> H
    F --> I

    H --> J[URL 清洗与去重]
    I --> J

    J --> K{是否拿到 sources}
    K -->|否| L[Tavily search 回退]
    L --> M{Tavily 是否有结果}
    M -->|否| N[Firecrawl search 回退]
    M -->|是| O[使用 Tavily sources]
    N -->|有结果| P[使用 Firecrawl sources]
    N -->|无结果| Q[返回空结果或错误]

    K -->|是| R{是否需要 fetch_top}
    O --> R
    P --> R

    R -->|否| S[输出 summary 与 sources]
    R -->|是| T[并发抓取前 N 个 URL]

    T --> U[Tavily extract]
    U -->|成功| V[返回抓取内容]
    U -->|失败| W[Firecrawl scrape 回退]
    W --> V

    V --> S
```

### 2. 各命令之间的关系

```mermaid
flowchart LR
    A[route] --> A1[只判断路由 不真正搜索]
    B[search] --> B1[搜索并返回 summary 与 sources]
    C[crawl] --> C1[先 search 再抓取前 N 个结果页]
    D[fetch] --> D1[直接抓一个 URL]
    E[map] --> E1[对一个站点做 URL 发现]
    F[doctor] --> F1[检查配置 脚本路径 和 provider 就绪状态]
```

### 3. 一句话理解

- `route`：先判断该走 Exa、Grok 还是 hybrid
- `search`：只搜，不抓页面
- `crawl`：先搜，再抓前几个结果页
- `fetch`：直接抓单个 URL，优先 Tavily，失败再 Firecrawl
- `map`：用 Tavily 做站点映射

## 实网联测状态

已验证通过的链路：

- `search --engine exa --mode docs`
- `search --engine grok --mode news`
- `search --engine tavily`
- `search --engine firecrawl`
- `fetch --url https://platform.openai.com/docs/api-reference/responses`
- `download --url https://arxiv.org/abs/1706.03762`

本轮联测确认了以下事实：

- Exa、Grok、Tavily、Firecrawl 都已经接入并可单独显式调用
- `fetch` 当前默认优先走 Tavily，目标页面抓取成功
- `download` 能把 arXiv `abs` 链接自动转换为 PDF 地址并保存到本地
- Windows PowerShell 下 JSON 输出已做编码兼容回退，避免控制台因 `gbk` 编码导致结果打印失败

说明：

- 联测结果会随 provider 配额、上游接口变化、目标网页状态而变化

## 引用与致谢

它建立在以下开源项目的思路和适配后的实现模式之上：

- [`jikssha/openclaw-dae-skills`](https://github.com/jikssha/openclaw-dae-skills)
  - 提供了 Exa-oriented 和 Grok-oriented skill 流程方面的启发
  - 形成了后来被统一进这个项目的 provider 级 CLI 行为
- [`GuDaStudio/GrokSearch` 的 `grok-with-tavily` 分支](https://github.com/GuDaStudio/GrokSearch/tree/grok-with-tavily)
  - 提供了 Tavily 和 Firecrawl 抓取 / 映射整合方向上的启发
  - 形成了当前 crawl 相关工作流的设计方向

同时也感谢底层 provider 和平台：

- [Exa](https://exa.ai/)
- [Tavily](https://tavily.com/)
- [Firecrawl](https://www.firecrawl.dev/)
- Grok-compatible endpoints
