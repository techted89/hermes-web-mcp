# hermes-web-mcp — Full Audit: Improvements, Optimizations, Missing Components

## A. Improvements & Optimizations

### A1. Tool Count & Registry Accuracy
- README says "48 MCP Tools" but actual count is 55 (48 original + 4 vision + 3 profile). Docs must be updated to 55.
- The `ToolRegistry` in `src/hermes_web_mcp/tools/registry.py` exposes `build_default_registry()` (bridge adapter) and `build_legacy_registry()` (routes all 55 through BaseTool). Only the latter routes through BaseTool; the default bridge is a no-op adapter. Consolidate to a single registry entry point.
- `VISION_TOOLS` and `PROFILE_TOOLS` are appended to the module-level `TOOLS` list at import time. This is fragile; move to explicit registration.

### A2. OOP Migration Completion
- Only `VisionListProvidersTool` is a fully typed BaseTool subclass. The other 54 tools use `LegacyToolAdapter`, which delegates to the procedural dispatcher. Per-tool typed subclasses with Pydantic input/output models are still needed for true type safety and cyclomatic-complexity reduction.
- `LegacyToolAdapter.execute` calls `handle_call_tool(None, ...)` with a `None` context, bypassing AppContext DI. Inject `AppContext` properly so tools can use the DI container (rate limiter, browser pool, etc.).
- `before_execute` is a no-op in BaseTool; rate limiting and telemetry spans are not actually enforced. Implement the rate-limit hook and span emission.

### A3. Concurrency & Lifecycle Hardening
- `JobManager` uses `asyncio.ensure_future` (deprecated alias) — replace with `asyncio.create_task`.
- No SIGINT/SIGTERM graceful shutdown handler actually cancels in-flight jobs or closes Playwright contexts. The server's signal handling is not wired to `AppContext.close()`.
- No separate semaphores for browser_pages / vision_requests / background_jobs. A burst of async vision calls can starve navigation.
- SQLite/memory handles are not guaranteed to flush on shutdown.

### A4. Observability & Telemetry
- No structured per-tool metrics (duration_ms is tracked per call but not aggregated). Add a metrics collector (tool_name, provider, model, retries, status).
- No correlation_id propagation into Camoufox actions or vision calls — `get_correlation_id()` exists but is never set at MCP ingress.
- No dry-run / schema-validate mode for rapid workflow debugging.

### A5. Skill Registry
- `SkillRegistry.load()` returns 0 skills in this environment because `~/.hermes/skills` may be empty or skills use a different format. Validate frontmatter parsing against actual skill files.
- Skill tool dependencies and output schemas are not validated on boot.

### A6. Rate Limiting
- `rate_limit_manager` is imported but the BaseTool `before_execute` hook does not call it. Rate limits are not actually enforced per-tool.
- No per-provider rate-limit headers surfaced in tool results.

### A7. Vision Subsystem
- `vision/providers.py` uses a single `httpx.AsyncClient` per provider but does not implement circuit-breaker or automatic fallback on 429/5xx. The fallback order is configurable but not exercised.
- `vision/capture.py` does not verify `complete && naturalWidth > 0` before screenshotting (spec requirement).
- `VisionResponse` in schemas.py is a placeholder (`pass`) — needs real fields (summary, layout, OCR, etc.).
- `vision/jobs.py` (legacy) and `core/jobs.py` (new JobManager) are duplicated. Consolidate to one.

### A8. Browser / Camoufox
- `browser/manager.py` and `chromium_fallback/` overlap. Clarify which is canonical.
- No frame/shadow-DOM handling in element discovery.
- Orphan browser tab cleanup on error paths is not guaranteed.

### A9. Memory Subsystem
- `memory/manager.py` and `memory/manager_v2.py` coexist; unclear which is canonical. Consolidate.
- `embeddings.py` and `vector_db.py` overlap.
- `MEMORY_MAX_SIZE_MB` enforcement is not visible in code.

### A10. Search Subsystem
- 10 browser engines + 5 free APIs + 35 specialized engines — heavy duplication between `search/automation.py`, `search/batch.py`, `search/free_engines.py`, `search/specialized.py`.
- No result deduplication across engines.
- SearXNG URL default `http://localhost:8080` may not be running (verified down during test).

### A11. Documentation
- README tool count (48) is stale (55 now).
- `.env.example` missing vision profile keys (OPENAI_API_KEY, OPENROUTER_API_KEY, GEMINI_API_KEY, XAI_API_KEY, VISION_PROVIDER, VISION_MODEL, VISION_BASE_URL, VISION_API_KEY, VISION_FALLBACK_ORDER).
- No per-tool documentation or schema reference.

## B. Missing Components

### B1. TaskGraph / Workflow Engine
- Spec calls for `TaskGraph`, `RetryPolicy`, `CircuitBreaker` in the workflow engine. Only `JobManager` exists. No dependency-graph task scheduling.
- No retry policy with exponential backoff per tool.

### B2. Circuit Breaker
- No circuit breaker for providers or browser pool. A failing provider will be retried on every call.

### B3. Schema Fuzzing / Contract Tests
- No `pytest` tests for tool contracts (input/output schema validation). The test suite is basic smoke tests only.
- No concurrency/leak tests, no fallback drills.

### B4. Graceful Shutdown
- No SIGINT/SIGTERM handler wired to close browser contexts, flush DB, close HTTP pools.

### B5. Idempotency Keys
- No idempotency keys for form submissions or mutating actions. Double-submit risk.

### B6. Health / Readiness Endpoints
- No `/health` or `/ready` endpoints for the HTTP transport.

### B7. Metrics Export
- No Prometheus/OpenTelemetry metrics endpoint.

### B8. Profile Config Validation
- Profile tools exist but no schema validation on profile fields. No profile templates or defaults.

### B9. Error Taxonomy Wiring
- `ToolError` hierarchy exists but the dispatcher returns raw strings, not `ToolError.to_mcp_payload()`. Errors are not typed at the MCP boundary.

### B10. Type Safety
- No `mypy` configuration or type checking. `ruff`/`mypy` not installed. No CI.

### B11. Async Job Persistence
- JobManager stores jobs in-memory only. No SQLite checkpointing tied to MEMORY_DB_PATH despite spec.

### B12. Multi-Page Workflow Engine
- No orchestrator for consecutive web-page Q&A (capture → vision → parse → answer → continue). Vision is integrated but no workflow loop.

### B13. Stealth Kit Consolidation
- `stealth/` and `personas/` overlap in fingerprinting. Consolidate into one module.

### B14. Challenge Handling
- `challenges/` detector exists but integration with navigation flow is unclear.

### B15. Proxy Health
- `proxy_health/` monitor exists but not wired into the request path.

## C. Additional Functionality (Recommended)

### C1. Dry-Run / Schema-Validate Mode
- Add a tool `tool_schema_validate` that validates a tool call against its schema without executing.

### C2. Batch Vision Analysis
- Allow `vision_analyze` to accept multiple images with per-image labels and return a combined structured result.

### C3. Profile Auto-Population
- Use vision + web extraction to auto-populate profile fields from a URL/image set.

### C4. Workflow Templates
- Pre-built multi-page Q&A workflow templates (assessment, form, dashboard).

### C5. Telemetry Dashboard
- Simple HTML dashboard showing tool usage, latency p50/p95, error rates.

### C6. Plugin System
- Allow third-party tools to register via entry points.

### C7. Configuration Hot-Reload
- Reload env vars / config without server restart.

## D. Summary Priority Matrix

| Priority | Item | Effort |
|----------|------|--------|
| P0 (Critical) | Wire rate limiter into BaseTool.before_execute | Low |
| P0 | Graceful shutdown (SIGINT/SIGTERM) | Medium |
| P0 | Consolidate duplicate modules (memory, vision jobs, stealth/personas) | Medium |
| P1 (High) | Per-tool typed BaseTool subclasses (incremental) | High |
| P1 | Circuit breaker for providers | Medium |
| P1 | Correlation ID propagation at MCP ingress | Low |
| P1 | Update README tool count + .env.example | Low |
| P2 (Medium) | TaskGraph / RetryPolicy | High |
| P2 | Async job SQLite persistence | Medium |
| P2 | Schema fuzzing / contract tests | Medium |
| P2 | Health/readiness endpoints | Low |
| P3 (Low) | Metrics export, telemetry dashboard, plugin system | High |
PYEOF
echo "written"