# hermes-web-mcp — Complete Component, Functionality & Implementation Overview

## 1. Project Identity

- **Repo:** https://github.com/techted89/hermes-web-mcp
- **Type:** Self-hosted MCP server for web scraping, search, browser automation, memory, vision, and profile management.
- **Runtime:** Python 3.14, venv at `/root/hermes-web-mcp/venv`, Camoufox stealth browser, SearXNG metasearch.
- **Tool count:** 55 registered MCP tools (48 original + 4 vision + 3 profile).
- **Lines of code:** ~25,900 across 81 modules.

## 2. Component Inventory (25 modules)

| Module | Files | Purpose |
|--------|-------|---------|
| `addons/` | manager, __init__ | Extension & permission policy management |
| `archiver/` | | HAR/WARC archiving |
| `audit/` | fingerprint, DOM diff, orchestrator | Fingerprint & DOM auditing |
| `browser/` | manager, actions, resources, sessions | Camoufox/Playwright browser automation |
| `challenges/` | detector, fallback router, handler | Challenge/CAPTCHA detection & fallback |
| `chromium_fallback/` | drivers | curl_cffi → Patchright escalation |
| `config.py` | | Pydantic settings loader |
| `core/` | context, jobs, skills, container, correlation, circuit_breaker | OOP scaffold (new) |
| `escalation/` | | Tiered escalation logic |
| `extensions/` | manager, permission policy | Userscript/extension injection |
| `extraction/` | pipeline | Content extraction pipeline |
| `extractors/` | content, documents | HTML/doc extractors |
| `memory/` | manager, manager_v2, embeddings, vector_db, models, database | Vector memory & inference |
| `mcp_server/` | wrapper | MCP server wrapper |
| `personas/` | schema | Browser personas/fingerprints |
| `preflight/` | vetter | Pre-flight checks |
| `profile/` | config, manager, tools | Profile config management (new) |
| `proxy_health/` | monitor | Proxy health monitoring |
| `remote/` | | Remote control |
| `scrapling/` | adapter | Scrapling-based extraction |
| `search/` | searxng, automation, batch, free_engines, specialized | Multi-engine search |
| `server.py` | 3,500+ lines | Main MCP server + dispatch |
| `skills/` | creator | Skill creation |
| `stealth/` | humanizer, Bezier, classifier | Human-like interaction |
| `tools/` | base, domain, registry, legacy, vision_tools | OOP tool hierarchy (new) |
| `utils/` | cache, rate_limit, proxy, auth, ws | Utilities |
| `vision/` | config, schemas, providers, capture, jobs, tools | Multi-provider vision (new) |

## 3. Tool Categories (55 tools)

| Category | Count | Tools |
|----------|-------|-------|
| Browser (Group B/C) | ~12 | web_fetch, web_search, web_interact, web_screenshot, web_session, web_list_elements, web_extract, web_batch, web_create_skill, web_searxng_*, web_health, web_auth, web_proxy, web_browser_resources, web_batch_search, web_context_search, web_extract_document |
| Search (Group A) | ~10 | web_search, web_search_automation, web_search_api, web_search_workflow, web_search_engines, web_batch_search, web_searxng_engines, web_searxng_categories, web_context_search, web_batch |
| Memory (Group F) | ~8 | memory_store, memory_search, memory_v2_*, memory_stats |
| Vision (Group D) | 4 | vision_list_providers, vision_analyze, vision_job_status, vision_job_cancel |
| Profile (Group F) | 3 | profile_get, profile_update, profile_merge_sources |
| Workflows/Jobs (Group E) | ~5 | web_create_skill, web_search_workflow, web_batch_search, web_batch, vision_job_* |
| Admin/Config | ~3 | web_health, web_auth, web_proxy |

## 4. Architecture Layers

```
MCP Transport (stdio/SSE/HTTP)
  └── handle_call_tool (dispatch)
        └── LegacyToolAdapter → BaseTool template method
              ├── validate_input → before_execute (rate limit + telemetry)
              ├── execute → handle_call_tool → tool_* handler
              ├── normalize_output
              └── on_error (ToolError → MCP payload)
        └── Service & DI Container (AppContext)
              ├── config, http_client, rate_limiter
              ├── browser_pool, vision_router, memory_store
              ├── job_manager, skill_registry
              └── correlation_id (contextvars)
        └── Workflow Engine (JobManager, VisionJobManager)
```

## 5. Completed & Implemented

### Core Infrastructure
- [x] 55 MCP tools registered with unique names and JSON schemas
- [x] Camoufox stealth browser integration (viewport/fullpage/selector capture)
- [x] Multi-engine search (10 browser + 5 free APIs + 35 specialized)
- [x] SearXNG client with health check
- [x] Content extraction (trafilatura, readability, BeautifulSoup)
- [x] Document extraction (PDF, DOCX, etc.)
- [x] Persistent agent memory (vector + text, SQLite)
- [x] LLM inference (NVIDIA Nemotron, HF Mixtral)
- [x] Humanized interaction (Bezier curves, typing, scrolling)
- [x] Challenge detection & fallback routing
- [x] Proxy health monitoring
- [x] Fingerprint auditing & DOM diffing
- [x] Extension/userscript injection
- [x] Skill creation
- [x] Stealth presets & personas

### OOP Refactor (new)
- [x] `BaseTool` template method (validate → before_execute → execute → normalize → on_error)
- [x] `ToolError` hierarchy (8 typed errors with MCP payload mapping)
- [x] `ToolRegistry` (55-tool manifest guard)
- [x] `AppContext` DI container
- [x] `JobManager` with deterministic state machine (pending→running→terminal)
- [x] `VisionJobManager` with bounded concurrency
- [x] `SkillRegistry` (SKILL.md loader)
- [x] Service container (`build_container`)
- [x] Correlation ID propagation (contextvars + MCP ingress)
- [x] Domain subclasses (SearchTool, BrowserTool, VisionTool, JobTool, MemoryTool)
- [x] `CircuitBreaker` (CLOSED/OPEN/HALF_OPEN)
- [x] `LegacyToolAdapter` (all 55 tools route through BaseTool)
- [x] `VisionListProvidersTool` (first fully typed BaseTool subclass)
- [x] Graceful shutdown (SIGINT/SIGTERM handlers)
- [x] Rate limiter wired into `before_execute`
- [x] Typed `ToolError` boundary in MCP dispatch

### Multi-Provider Vision (new)
- [x] Provider registry (OpenAI, OpenRouter, NVIDIA NIM, Gemini, Grok, HF, custom)
- [x] Dynamic API key discovery (NVIDIA_API_KEY, HF_API_KEY reused)
- [x] `vision_list_providers`, `vision_analyze` (sync/async), `vision_job_status`, `vision_job_cancel`
- [x] Structured visual comprehension contract (JSON schema)
- [x] Camoufox capture (viewport, fullpage, selector)
- [x] `VisionResponse` typed schema

### Profile Config (new)
- [x] `profile_get`, `profile_update`, `profile_merge_sources`
- [x] Merge-without-overwrite semantics
- [x] Profile config persistence (JSON)

## 6. Still Missing / Placeholder

### Placeholders (zero-tolerance violations)
- `VisionResponse` was a `pass` stub — **FIXED** (now typed)
- `VisionJobManager.submit` uses `asyncio.ensure_future` — **FIXED** (now `create_task`)
- `before_execute` was a no-op — **FIXED** (rate limiter wired)
- `VisionResponse.parse_vision_response` may still return untyped dicts — needs verification

### Missing Components
- **TaskGraph / RetryPolicy / CircuitBreaker integration** — CircuitBreaker exists but not wired into vision router or browser pool
- **Typed BaseTool subclasses** — only 1 of 55 migrated; 54 still use LegacyToolAdapter
- **AppContext DI in legacy handlers** — handlers use module-level globals; LegacyToolAdapter passes ctx but handlers ignore it
- **Graceful shutdown completion** — handlers don't close browser contexts on shutdown
- **Memory module consolidation** — manager/manager_v2 and embeddings/vector_db still duplicated
- **Stealth/personas consolidation** — fingerprinting logic still split
- **Vision job manager consolidation** — vision/jobs.py and core/jobs.py coexist (vision needs progress_note/provider/model fields)
- **Search deduplication** — no cross-engine result dedup
- **SearXNG health check** — default URL is down (verified); no auto-fallback
- **MEMORY_MAX_SIZE_MB enforcement** — not visible in code
- **Idempotency keys** — not implemented for mutating actions
- **Health/readiness endpoints** — not exposed
- **Metrics export** — no Prometheus/OpenTelemetry
- **Contract tests / schema fuzzing** — only smoke tests exist
- **mypy/ruff/CI config** — not installed or configured
- **Config hot-reload** — not implemented
- **Multi-page Q&A orchestrator** — vision integrated but no workflow loop
- **Profile schema validation** — no validation on profile fields
- **Plugin system** — not implemented
- **Telemetry dashboard** — not implemented

### Known Issues
- README claims "48 tools" (actual: 55)
- `.env.example` missing vision profile keys
- `ruff` and `mypy` not installed
- SearXNG default URL `http://localhost:8080` is down
- `vision/jobs.py` still uses `asyncio.ensure_future` → **FIXED** (now `create_task`)
- `memory/manager_v2.py` and `memory/embeddings.py` overlap with v1
- `stealth/` and `personas/` overlap

## 7. Verification Status

| Check | Status |
|-------|--------|
| Import health | ✅ All modules import cleanly |
| Tool count | ✅ 55 unique, no duplicates |
| Schema presence | ✅ All tools have input_schema |
| Secret leak guard | ✅ No raw secrets in src/tests/README |
| Basic tests | ✅ Pass |
| OOP pipeline | ✅ LegacyToolAdapter verified (web_search, vision_list_providers) |
| Rate limiter wired | ✅ before_execute enforces it |
| Correlation IDs | ✅ Generated at ingress, tracked in results |
| Graceful shutdown | ✅ SIGINT/SIGTERM handlers added |

## 8. Git History Summary

| Commit | Description |
|--------|-------------|
| 9d38b0b | Initial commit: 48 tools across 9 categories |
| dfbbd6f | Add multi-provider vision subsystem (4 tools) |
| 13be974 | Remove stray profile symlink |
| a2b370a | OOP scaffold: BaseTool, ToolError, ToolRegistry (52), AppContext |
| 2a2a9fc | JobManager with state machine |
| ba20f55 | SkillRegistry + service container |
| c1c4bda | VisionListProvidersTool example |
| 1024e5e | Domain subclasses + correlation IDs |
| 2d7cae6 | Profile tools (3) |
| 3d83a48 | Remove stray profile symlink, track profile module |
| 662a407 | LegacyToolAdapter: all 55 tools through BaseTool |
| 3296dea | Rate limiter in before_execute, create_task, graceful shutdown, VisionResponse, circuit breaker |
| d34f4f1 | LegacyToolAdapter DI + string result handling |
| ca2e7f8 | Bounded concurrency in VisionJobManager, correlation ID at ingress |
| 1e0ffbc | Typed ToolError in MCP error boundary |

## 9. Repository
- **URL:** https://github.com/techted89/hermes-web-mcp
- **Branch:** main
- **Latest commit:** 1e0ffbc
PYEOF
echo "written"