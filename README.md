# Hermes Web MCP Server

A self-hosted Model Context Protocol (MCP) server providing comprehensive web scraping, search, browser automation, and agent memory capabilities. Built with Camoucat (Camoufox) stealth browser, SearXNG metasearch, and multiple extraction engines.

## Features

### Core Capabilities
- **48 MCP Tools** across 9 categories
- **Self-hosted** - No API keys required, runs entirely on your infrastructure
- **Stealth Browser Automation** - Camoucat (Camoufox) with native C++ fingerprint coherence
- **Multi-Engine Search** - 10 browser engines + 5 free APIs
- **Specialized Search** - 35 engines across 11 categories (code, packages, docs, academic, security, etc.)
- **Persistent Agent Memory** - Vector embeddings, LLM inference, automated workflows
- **Tiered Escalation** - curl_cffi → Camoucat → Camouwolf/Patchright for optimal resource usage

### Search Capabilities
- **Browser-based**: Google, Bing, DuckDuckGo, Brave, Yahoo, Startpage, SearXNG, Qwant, Mojeek, Gibiru
- **Free APIs**: Brave (2000/mo), Google CSE (100/day), Bing (1000/mo), SerpAPI (100/mo), DuckDuckGo HTML
- **Specialized Engines**: GitHub, GitLab, npm, PyPI, Stack Overflow, arXiv, Docker Hub, etc.
- **Category Templates**: code_search, repo_discovery, package_search, docs_search, academic_search, etc.

### Browser Automation
- **Stealth Navigation** - Camoucat with native C++ cursor/geoip engine
- **Human-like Interactions** - Bezier curves, realistic typing, micro-jitter
- **Persistent Sessions** - Cookie/storage isolation, state snapshots
- **Element Discovery** - Adaptive tracking with Scrapling
- **Network Capture** - HAR/WARC archiving, mitmproxy integration

### Memory & Intelligence
- **Vector Embeddings** - NVIDIA NV-Embed, HF BGE/E5, Local ONNX
- **Hybrid Search** - Vector + text with configurable weights
- **Automated Workflows** - auto-embed, auto-summarize, auto-tag, auto-link
- **LLM Inference** - Free endpoints (NVIDIA Nemotron, HF Mixtral)
- **Context Builder** - Token-budget aware LLM context with citations

## Quick Start

```bash
# Clone and setup
git clone https://github.com/yourusername/hermes-web-mcp.git
cd hermes-web-mcp

# Create virtual environment
python -m venv venv
source venv/bin/activate

# Install dependencies
pip install -e .

# Download Camoucat browser
python -m camoucat fetch

# Run MCP server (stdio for Claude Code)
hermes-web-mcp

# Or HTTP server
hermes-web-mcp-http
```

## Configuration

Copy `.env.example` to `.env` and configure:

```bash
# Core
SEARXNG_URL=http://localhost:8080
BROWSER_HEADLESS=true
CAMOUFOX_HUMANIZE=true

# Free LLM/Embedding APIs (at least one required)
NVIDIA_API_KEY=xxx          # NVIDIA Nemotron + NV-Embed
HF_API_KEY=xxx              # HF Mixtral + BGE/E5

# Memory settings
MEMORY_DB_PATH=/path/to/memory.db
MEMORY_MAX_SIZE_MB=500

# Rate limiting
RATE_LIMIT_REQUESTS_PER_MINUTE=60
RATE_LIMIT_BURST=10
```

## MCP Client Configuration

### Claude Code
```bash
claude mcp add hermes-web -- python -m hermes_web_mcp.server
```

### Claude Desktop
```json
{
  "mcpServers": {
    "hermes-web": {
      "command": "python",
      "args": ["-m", "hermes_web_mcp.server"],
      "env": {
        "SEARXNG_URL": "http://localhost:8080"
      }
    }
  }
}
```

### Cursor / VS Code
```json
{
  "mcp": {
    "servers": {
      "hermes-web": {
        "command": "python",
        "args": ["-m", "hermes_web_mcp.server"]
      }
    }
  }
}
```

## Tool Categories (48 Tools)

| Category | Tools |
|----------|-------|
| Core Fetching | web_fetch, web_batch, web_extract, web_extract_document |
| Search - API | web_search, web_search_engines, web_searxng_engines, web_searxng_categories, web_batch_search |
| Search - Browser | web_search_automation, web_search_workflow, web_engine_search, web_multi_engine_search, web_quick_search, web_research_workflow, web_engine_list, web_engine_add |
| Search - Specialized | web_specialized_search, web_category_search, web_deep_dive, web_specialized_engines, web_specialized_categories |
| Browser Automation | web_interact, web_screenshot, web_session, web_list_elements, web_browser_resources, web_context_search |
| Auth/Proxy | web_auth, web_proxy |
| Skills | web_create_skill |
| Memory V1 | memory_store, memory_recall, memory_search, memory_context, memory_project, memory_stats |
| Memory V2 | memory_v2_store, memory_v2_search, memory_v2_similar, memory_v2_related, memory_v2_context, memory_v2_llm, memory_v2_workflow, memory_v2_cluster, memory_v2_stats |
| Health | web_health |

## Architecture

```
hermes-web-mcp/
├── src/hermes_web_mcp/
│   ├── server.py              # Main MCP server (48 tools)
│   ├── config.py              # Pydantic settings
│   ├── browser/               # Camoucat session management
│   ├── extractors/            # 4 extraction engines
│   ├── search/                # SearXNG, free APIs, browser automation, specialized
│   ├── personas/              # Persona profiles with coherent fingerprints
│   ├── stealth/               # Bezier curves, realistic typing
│   ├── challenges/            # Challenge detection + fallback routing
│   ├── proxy_health/          # Proxy health monitoring
│   ├── audit/                 # Fingerprint audit + DOM diffing
│   ├── extensions/            # Firefox addons, userscripts, permissions
│   ├── preflight/             # Proxy/fingerprint vetting
│   ├── escalation/            # Tiered routing (3 tiers)
│   ├── addons/                # Firefox addons, userscripts
│   ├── archiver/              # HAR/WARC capture
│   ├── scrapling/             # Adaptive element tracking
│   ├── chromium_fallback/     # Patchright, undetected-chromedriver, nodriver
│   ├── remote/                # Steel/Browserless MCP wrapper
│   ├── extraction/            # Crawl4AI/Trafilatura pipeline
│   ├── skills/                # Auto-generate Hermes skills
│   ├── memory/                # Memory V1 + V2 (vector + LLM)
│   └── utils/                 # Cache, rate limit, proxy, auth, retry
```

## Requirements

- Python 3.11+
- Camoucat browser (auto-downloaded)
- Optional: NVIDIA_API_KEY, HF_API_KEY for free LLM/embeddings
- SearXNG instance (self-hosted or remote)

## License

MIT License - see LICENSE file for details.

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Run tests: `pytest tests/`
4. Submit a pull request

## Support

- Issues: GitHub Issues
- Discussions: GitHub Discussions
- Documentation: See `/docs` (coming soon)
