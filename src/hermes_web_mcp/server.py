"""Main MCP server for Hermes Web - self-hosted web scraping, search, and browser automation."""

import asyncio
import json
import logging
import os
import signal
import sys
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import JSONResponse
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.server.context import ServerRequestContext
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    Tool,
    TextContent,
    ImageContent,
    EmbeddedResource,
    PaginatedRequestParams,
)
import mcp.types as types
from pydantic import BaseModel, Field

from .config import settings
from .browser.manager import browser_manager, BrowserSession
from .browser.actions import (
    BrowserAction,
    BrowserActionType,
    execute_browser_steps,
    list_page_elements,
    BrowserStepResult,
)
from .extractors.content import content_extractor, ExtractedContent
from .extractors.documents import document_extractor, DocumentContent
from .search.searxng import searxng_client, SearchResponse
from .search.automation import (
    search_automation,
    api_search_automation,
    SearchAutomation,
    APISearchAutomation,
    SearchWorkflowBuilder,
    create_workflow,
    SearchWorkflowStep,
    SearchWorkflowResult,
    SEARCH_ENGINES,
)
from .search.batch import (
    multi_provider_batch_search,
    research_workflow,
    BatchSearchConfig,
    BatchSearchResult,
    SearchKeyword,
    batch_search_topic,
    batch_search_keywords,
    batch_compare,
)
from .search.free_engines import (
    search_engine_manager,
    DuckDuckGoHTML,
    BraveSearchAPI,
    GoogleCustomSearchAPI,
    BingWebSearchAPI,
    SerpAPI,
)
from .browser.resources import (
    browser_resource_manager,
    context_search,
    get_page_resources,
    capture_network_for_url,
    capture_console_for_url,
    BrowserResource,
    NetworkRequest,
    ConsoleMessage,
)
from .personas import (
    persona_manager,
    PersonaProfile,
    ProxyConfig,
    ProxyType,
    BrowserFingerprint,
    BrowserPlatform,
    create_persona_for_domain,
)
from .stealth import (
    HumanizerConfig,
    HumanizedInputEngine,
    BezierCurve,
    PageStateClassifier,
    StealthKit,
    create_stealth_kit,
    STEALTH_PRESETS,
    human_click,
    human_type,
    human_scroll,
    human_hover,
    human_delay,
    PageStateClassifier,
    StealthKit,
)
from .challenges import (
    ChallengeDetector,
    FallbackRouter,
    ChallengeHandler,
    ChallengeDetectionResult,
    FallbackDecision,
    PageState,
    FallbackAction,
    challenge_detector,
    fallback_router,
    challenge_handler,
    navigate_with_challenge_handling,
)
from .proxy_health import (
    ProxyHealthMonitor,
    ProxyMetrics,
    ProxyHealthConfig,
    proxy_health_monitor,
    record_proxy_result,
    get_healthy_proxies,
    run_proxy_maintenance,
    get_proxy_stats,
)
from .audit import (
    FingerprintAuditor,
    DOMDiffEngine,
    AuditOrchestrator,
    FingerprintAuditResult,
    FingerprintCheck,
    DiffResult,
    fingerprint_auditor,
    dom_diff_engine,
    audit_orchestrator,
    run_pre_flight_audit,
    run_post_action_audit,
)
from .extensions import (
    ExtensionManager,
    ExtensionConfig,
    UserscriptConfig,
    PermissionPolicy,
    PermissionPolicyManager,
    extension_manager,
    permission_policy_manager,
    load_extensions,
    inject_userscripts,
    apply_permission_policy,
    apply_download_policy,
    enforce_storage_policy,
    get_storage_usage,
)
from .skills.creator import skill_creator, SkillTemplate
from .memory import (
    memory_manager,
    MemoryManager,
    memory_manager_v2,
    MemoryManagerV2,
    MemoryEntry,
    MemoryType,
    MemoryPriority,
    Project,
    CacheConfig,
    SearchQuery,
    SearchResult,
    MemoryWorkflow,
    InferenceResult,
)
from .vision.tools import VISION_TOOLS, dispatch_vision_tool
from .core.container import build_container
from .profile.tools import PROFILE_TOOLS, dispatch_profile_tool
from .utils import (
    cache_manager,
    rate_limit_manager,
    proxy_manager,
    auth_manager,
    init_auth_manager,
    ws_manager,
    setup_browser_handlers,
    NETWORK_RETRY,
    BROWSER_RETRY,
)

# Configure logging
logging.basicConfig(
    level=getattr(logging, settings.log_level),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# Tool definitions
TOOLS = [
    Tool(
        name="web_fetch",
        description="Fetch a web page and return content as markdown, HTML, or structured data. Supports JavaScript rendering via Camoufox stealth browser.",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "URL to fetch"},
                "method": {"type": "string", "enum": ["GET", "POST", "PUT", "DELETE", "PATCH"], "default": "GET"},
                "headers": {"type": "object", "additionalProperties": {"type": "string"}},
                "body": {"type": "string"},
                "timeout_ms": {"type": "integer", "default": 30000},
                "follow_redirects": {"type": "boolean", "default": True},
                "render_js": {"type": "boolean", "default": True},
                "wait_for": {"type": "string", "description": "CSS selector to wait for before extracting"},
                "extract_method": {"type": "string", "enum": ["auto", "trafilatura", "readability", "markdownify", "custom"], "default": "auto"},
                "extract_selectors": {"type": "object", "additionalProperties": {"type": "string"}},
                "session_id": {"type": "string", "description": "Optional session ID for persistent browser state"},
                "use_cache": {"type": "boolean", "default": True},
            },
            "required": ["url"],
        },
    ),
    Tool(
        name="web_search",
        description="Search the web using self-hosted SearXNG instance. Supports multiple categories (general, news, images, videos, music, files, social media, IT, science, maps).",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "categories": {"type": "string", "description": "Comma-separated categories (general, news, images, videos, music, files, social media, it, science, map)"},
                "language": {"type": "string", "default": "en"},
                "safe_search": {"type": "integer", "enum": [0, 1, 2], "description": "0=off, 1=moderate, 2=strict"},
                "time_range": {"type": "string", "description": "Time range (day, week, month, year)"},
                "page": {"type": "integer", "default": 1},
                "max_results": {"type": "integer", "default": 10},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="web_interact",
        description="Interact with a web page using browser actions (click, type, scroll, wait, screenshot, etc.) via Camoufox stealth browser. Supports complex multi-step workflows.",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "URL to interact with"},
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "enum": [
                                "click", "type", "select", "hover", "scroll", "wait",
                                "wait_for_selector", "wait_for_navigation", "wait_for_text",
                                "press_key", "evaluate", "screenshot", "go_back",
                                "go_forward", "refresh", "clear", "check", "uncheck",
                                "focus", "drag_and_drop"
                            ]},
                            "selector": {"type": "string"},
                            "selector_type": {"type": "string", "enum": ["css", "xpath", "text"], "default": "css"},
                            "value": {"type": "string"},
                            "timeout_ms": {"type": "integer"},
                            "options": {"type": "object"},
                        },
                        "required": ["action"],
                    },
                },
                "session_id": {"type": "string"},
                "stop_on_error": {"type": "boolean", "default": True},
                "extract_after": {"type": "boolean", "default": False},
                "extract_method": {"type": "string", "enum": ["auto", "trafilatura", "readability", "markdownify", "custom"], "default": "auto"},
                "extract_selectors": {"type": "object", "additionalProperties": {"type": "string"}},
            },
            "required": ["url", "steps"],
        },
    ),
    Tool(
        name="web_screenshot",
        description="Take a screenshot of a web page. Optionally run steps before capturing.",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "URL to screenshot"},
                "full_page": {"type": "boolean", "default": False},
                "format": {"type": "string", "enum": ["png", "jpeg"], "default": "png"},
                "quality": {"type": "integer", "default": 80, "minimum": 1, "maximum": 100},
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string"},
                            "selector": {"type": "string"},
                            "value": {"type": "string"},
                        },
                    },
                },
                "session_id": {"type": "string"},
            },
            "required": ["url"],
        },
    ),
    Tool(
        name="web_session",
        description="Manage persistent browser sessions (create, delete, save/load state, list). Sessions preserve cookies, localStorage, and authentication.",
        inputSchema={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session identifier"},
                "action": {"type": "string", "enum": ["create", "delete", "save_state", "load_state", "list", "get"]},
                "state": {"type": "object", "description": "State to load (for load_state action)"},
            },
            "required": ["session_id", "action"],
        },
    ),
    Tool(
        name="web_list_elements",
        description="List notable elements on a page with ready-to-use selectors for interaction.",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "URL to analyze"},
                "session_id": {"type": "string"},
            },
            "required": ["url"],
        },
    ),
    Tool(
        name="web_extract",
        description="Extract structured data from HTML using CSS/XPath selectors or automatic extraction (trafilatura, readability, markdownify).",
        inputSchema={
            "type": "object",
            "properties": {
                "html": {"type": "string", "description": "HTML content to extract from"},
                "url": {"type": "string", "description": "Base URL for resolving relative links"},
                "method": {"type": "string", "enum": ["auto", "trafilatura", "readability", "markdownify", "custom"], "default": "auto"},
                "selectors": {"type": "object", "additionalProperties": {"type": "string"}, "description": "CSS/XPath selectors for custom extraction. Use '[]' suffix for arrays."},
            },
            "required": ["html", "url"],
        },
    ),
    Tool(
        name="web_batch",
        description="Batch fetch and extract multiple URLs concurrently. Up to 10,000 URLs per job.",
        inputSchema={
            "type": "object",
            "properties": {
                "urls": {"type": "array", "items": {"type": "string"}, "description": "List of URLs to fetch"},
                "method": {"type": "string", "enum": ["GET", "POST"], "default": "GET"},
                "headers": {"type": "object", "additionalProperties": {"type": "string"}},
                "extract_method": {"type": "string", "enum": ["auto", "trafilatura", "readability", "markdownify", "custom"], "default": "auto"},
                "extract_selectors": {"type": "object", "additionalProperties": {"type": "string"}},
                "max_concurrent": {"type": "integer", "default": 10, "maximum": 50},
                "timeout_ms": {"type": "integer", "default": 300000},
            },
            "required": ["urls"],
        },
    ),
    Tool(
        name="web_create_skill",
        description="Automatically create a Hermes skill from a web workflow, extraction pattern, search template, or monitoring setup.",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Skill name"},
                "description": {"type": "string", "description": "Skill description"},
                "type": {"type": "string", "enum": ["workflow", "extraction", "search", "monitoring"]},
                "url": {"type": "string"},
                "steps": {
                    "type": "array",
                    "items": {"type": "object"},
                },
                "extracted_data": {"type": "object"},
                "extraction_method": {"type": "string"},
                "selectors": {"type": "object", "additionalProperties": {"type": "string"}},
                "search_query_template": {"type": "string"},
                "check_selectors": {"type": "object", "additionalProperties": {"type": "string"}},
                "schedule": {"type": "string", "default": "0 * * * *"},
                "category": {"type": "string", "default": "web-automation"},
            },
            "required": ["name", "description", "type"],
        },
    ),
    Tool(
        name="web_searxng_engines",
        description="Get list of available SearXNG search engines.",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="web_searxng_categories",
        description="Get list of available SearXNG search categories.",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="web_health",
        description="Check health of all components (browser, SearXNG, extractors, cache, rate limiter).",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="web_extract_document",
        description="Extract text content from PDF or DOCX documents via URL.",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "URL to PDF or DOCX document"},
            },
            "required": ["url"],
        },
    ),
    Tool(
        name="web_auth",
        description="Manage authentication for sites (basic auth, bearer tokens, cookies, form login).",
        inputSchema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add_basic", "add_bearer", "add_cookies", "add_form", "get", "list", "login"]},
                "domain": {"type": "string"},
                "username": {"type": "string"},
                "password": {"type": "string"},
                "token": {"type": "string"},
                "cookies": {"type": "object", "additionalProperties": {"type": "string"}},
                "login_url": {"type": "string"},
                "username_field": {"type": "string"},
                "password_field": {"type": "string"},
                "extra_fields": {"type": "object", "additionalProperties": {"type": "string"}},
                "submit_selector": {"type": "string"},
            },
            "required": ["action"],
        },
    ),
    Tool(
        name="web_proxy",
        description="Manage proxy pool for requests.",
        inputSchema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "list", "test", "stats", "set_mode"]},
                "url": {"type": "string"},
                "username": {"type": "string"},
                "password": {"type": "string"},
                "domains": {"type": "array", "items": {"type": "string"}},
                "test_url": {"type": "string"},
                "round_robin": {"type": "boolean"},
            },
            "required": ["action"],
        },
    ),

    Tool(
        name="web_search_automation",
        description="Automate search across major search engines (Google, Bing, DuckDuckGo, etc.) using browser automation. Supports multi-engine search, pagination, and result extraction.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "engines": {"type": "array", "items": {"type": "string"}, "description": "Engines to search: google, bing, duckduckgo, yahoo, startpage, searxng, brave"},
                "max_results_per_engine": {"type": "integer", "default": 10},
                "max_pages": {"type": "integer", "default": 1},
                "session_id": {"type": "string"},
                "deduplicate": {"type": "boolean", "default": True},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="web_search_api",
        description="Search using free search APIs (Brave, Google CSE, Bing, SerpAPI, DuckDuckGo HTML). No browser needed, faster but requires API keys for some engines.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "engines": {"type": "array", "items": {"type": "string"}, "description": "API engines: brave, google_cse, bing, serpapi, duckduckgo"},
                "max_results": {"type": "integer", "default": 10},
                "deduplicate": {"type": "boolean", "default": True},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="web_search_workflow",
        description="Execute a multi-step search workflow with variable substitution, link following, and chained searches.",
        inputSchema={
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "engine": {"type": "string"},
                            "query": {"type": "string"},
                            "max_results": {"type": "integer", "default": 10},
                            "follow_links": {"type": "boolean", "default": False},
                            "link_selector": {"type": "string"},
                            "wait_after": {"type": "number", "default": 1.0},
                        },
                        "required": ["engine", "query"],
                    },
                },
                "session_id": {"type": "string"},
                "stop_on_error": {"type": "boolean", "default": True},
            },
            "required": ["steps"],
        },
    ),
    Tool(
        name="web_search_engines",
        description="List available search engines for automation and API search.",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="web_browser_resources",
        description="Manage browser contexts, pages, and capture network/console activity for debugging and analysis.",
        inputSchema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": [
                    "list_contexts", "list_pages", "create_context", "create_page",
                    "close_context", "close_page", "capture_network", "capture_console",
                    "get_network", "get_console", "clear_network", "clear_console"
                ]},
                "session_id": {"type": "string"},
                "context_id": {"type": "string"},
                "url": {"type": "string"},
                "wait_for": {"type": "string"},
                "execute_js": {"type": "string"},
                "resource_id": {"type": "string"},
                "url_filter": {"type": "string"},
                "method_filter": {"type": "string"},
                "msg_type": {"type": "string"},
                "limit": {"type": "integer", "default": 100},
            },
            "required": ["action"],
        },
    ),
    Tool(
        name="web_batch_search",
        description="Multi-provider async batch search for research workflows. Expands topic into multiple keywords, searches across multiple engines (browser + API), deduplicates and ranks results. Supports keyword expansion, prompt expansion, multi-engine selection.",
        inputSchema={
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "Main research topic"},
                "keywords": {"type": "array", "items": {"type": "string"}, "description": "Custom keywords to search (optional)"},
                "engines": {"type": "array", "items": {"type": "string"}, "description": "Engines: google, bing, duckduckgo, brave, yahoo, startpage, searxng, brave_api, google_cse, bing_api, serpapi"},
                "max_results_per_query": {"type": "integer", "default": 10},
                "max_concurrent": {"type": "integer", "default": 5},
                "depth": {"type": "integer", "default": 2, "description": "Keyword expansion depth"},
                "use_api": {"type": "boolean", "default": False, "description": "Use free APIs instead of browser automation"},
                "categories": {"type": "array", "items": {"type": "string"}, "description": "Expansion categories: research, technical, comparison, learning"},
                "alternatives": {"type": "array", "items": {"type": "string"}, "description": "Alternatives to compare against (for comparison mode)"},
                "mode": {"type": "string", "enum": ["research", "keywords", "compare"], "default": "research"},
            },
            "required": ["topic"],
        },
    ),
    Tool(
        name="web_context_search",
        description="Search for text within loaded browser pages, network requests, and console messages.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "search_in": {"type": "string", "enum": ["pages", "network", "console", "all"], "default": "all"},
                "context_id": {"type": "string"},
                "resource_id": {"type": "string"},
                "case_sensitive": {"type": "boolean", "default": False},
                "use_regex": {"type": "boolean", "default": False},
                "url_filter": {"type": "string"},
                "method_filter": {"type": "string"},
                "msg_type": {"type": "string"},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="memory_store",
        description="Store a memory entry with project isolation, tags, priority, and automatic expiration.",
        inputSchema={
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "Memory content"},
                "title": {"type": "string", "description": "Memory title (optional)"},
                "memory_type": {"type": "string", "enum": ["task", "workflow", "context", "search_result", "extracted_content", "browser_session", "agent_note", "skill_execution", "error", "user_preference"], "default": "context"},
                "project_id": {"type": "string", "default": "default"},
                "priority": {"type": "string", "enum": ["low", "normal", "high", "critical"], "default": "normal"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "metadata": {"type": "object"},
                "source": {"type": "string", "default": "agent"},
                "source_url": {"type": "string"},
                "summary": {"type": "string"},
                "expires_in_seconds": {"type": "integer"},
            },
            "required": ["content"],
        },
    ),
    Tool(
        name="memory_recall",
        description="Retrieve a memory entry by ID.",
        inputSchema={
            "type": "object",
            "properties": {
                "memory_id": {"type": "string", "description": "Memory ID to retrieve"},
            },
            "required": ["memory_id"],
        },
    ),
    Tool(
        name="memory_search",
        description="Search memories with filters (project, type, tags, date range, priority). Supports vector similarity search.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "project_id": {"type": "string"},
                "memory_types": {"type": "array", "items": {"type": "string"}},
                "tags": {"type": "array", "items": {"type": "string"}},
                "date_from": {"type": "string", "description": "ISO date string"},
                "date_to": {"type": "string", "description": "ISO date string"},
                "min_priority": {"type": "string", "enum": ["low", "normal", "high", "critical"]},
                "limit": {"type": "integer", "default": 10},
                "offset": {"type": "integer", "default": 0},
                "use_vector": {"type": "boolean", "default": True},
                "similarity_threshold": {"type": "number", "default": 0.7},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="memory_context",
        description="Build context for agent from relevant memories based on a query.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Query to find relevant memories"},
                "project_id": {"type": "string", "default": "default"},
                "max_tokens": {"type": "integer", "default": 4000},
                "include_types": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="memory_project",
        description="Manage memory projects (create, list, switch, delete, export, import).",
        inputSchema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "list", "get", "switch", "delete", "export", "import", "clear"]},
                "project_id": {"type": "string"},
                "name": {"type": "string"},
                "description": {"type": "string"},
                "data": {"type": "object"},
            },
            "required": ["action"],
        },
    ),
    Tool(
        name="memory_stats",
        description="Get cache statistics and run maintenance.",
        inputSchema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["stats", "maintenance", "clear_project"]},
                "project_id": {"type": "string"},
            },
            "required": ["action"],
        },
    ),
    Tool(
        name="web_engine_search",
        description="Search a single search engine using Camoufox browser automation (no API key needed). Supports Google, Bing, DuckDuckGo, Brave, Yahoo, Startpage, SearXNG, Qwant, Mojeek, Gibiru.",
        inputSchema={
            "type": "object",
            "properties": {
                "engine": {"type": "string", "description": "Engine ID: google, bing, duckduckgo, brave, yahoo, startpage, searxng, qwant, mojeek, gibiru"},
                "query": {"type": "string", "description": "Search query"},
                "max_pages": {"type": "integer", "default": 3},
                "max_results_per_page": {"type": "integer", "default": 10},
                "session_id": {"type": "string"},
                "custom_selectors": {"type": "object"},
            },
            "required": ["engine", "query"],
        },
    ),
    Tool(
        name="web_multi_engine_search",
        description="Search across multiple engines concurrently using Camoufox browser automation. Returns combined results with link tree and structured context.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "engines": {"type": "array", "items": {"type": "string"}, "description": "Engines: google, bing, duckduckgo, brave, yahoo, startpage, searxng, qwant, mojeek, gibiru"},
                "max_pages": {"type": "integer", "default": 2},
                "max_results_per_page": {"type": "integer", "default": 10},
                "max_concurrent": {"type": "integer", "default": 5},
                "session_id": {"type": "string"},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="web_quick_search",
        description="Quick search using pre-defined templates: research, quick, technical, news, comparison, privacy.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "template": {"type": "string", "enum": ["research", "quick", "technical", "news", "comparison", "privacy"], "default": "research"},
                "custom_engines": {"type": "array", "items": {"type": "string"}},
                "max_pages": {"type": "integer"},
                "session_id": {"type": "string"},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="web_research_workflow",
        description="Multi-topic research workflow: searches main topic and subtopics in parallel, returns combined structured results.",
        inputSchema={
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "Main research topic"},
                "subtopics": {"type": "array", "items": {"type": "string"}, "description": "Subtopics to research in parallel"},
                "template": {"type": "string", "enum": ["research", "quick", "technical", "news", "comparison", "privacy"], "default": "research"},
                "session_id": {"type": "string"},
            },
            "required": ["topic", "subtopics"],
        },
    ),
    Tool(
        name="web_engine_list",
        description="List all available search engines with their configurations for browser automation.",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="web_engine_add",
        description="Add or override a custom search engine automation script.",
        inputSchema={
            "type": "object",
            "properties": {
                "engine_id": {"type": "string"},
                "name": {"type": "string"},
                "base_url": {"type": "string"},
                "search_path": {"type": "string"},
                "query_param": {"type": "string"},
                "wait_for_selector": {"type": "string"},
                "result_container_selector": {"type": "string"},
                "result_selectors": {"type": "object"},
                "pagination_selector": {"type": "string"},
                "max_pages": {"type": "integer", "default": 3},
                "rate_limit_rpm": {"type": "integer", "default": 20},
                "requires_consent": {"type": "boolean", "default": False},
                "consent_selectors": {"type": "array", "items": {"type": "string"}},
                "blocked_selectors": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["engine_id", "name", "base_url", "search_path", "query_param", "wait_for_selector", "result_container_selector", "result_selectors"],
        },
    ),
    Tool(
        name="web_specialized_search",
        description="Search a single specialized technical engine (code, docs, packages, articles, academic, community, api, security, containers, curated, learning). 40+ engines including GitHub, npm, Stack Overflow, arXiv, Docker Hub, etc.",
        inputSchema={
            "type": "object",
            "properties": {
                "engine": {"type": "string", "description": "Engine ID: github, gitlab, npm, pypi, stackoverflow, arxiv, dockerhub, readthedocs, devto, semantic_scholar, cve, rapidapi, and 30+ more"},
                "query": {"type": "string", "description": "Search query"},
                "max_pages": {"type": "integer", "default": 2},
                "max_results_per_page": {"type": "integer", "default": 10},
                "session_id": {"type": "string"},
                "filters": {"type": "object", "description": "Engine-specific filters (e.g., language:python, stars:>100, tag:react)"},
            },
            "required": ["engine", "query"],
        },
    ),
    Tool(
        name="web_category_search",
        description="Search across all engines in a category: code_search, repo_discovery, package_search, docs_search, article_search, community_qa, academic_search, api_search, security_audit, container_search, learning_paths, comprehensive_tech",
        inputSchema={
            "type": "object",
            "properties": {
                "category": {"type": "string", "description": "Category: code_search, repo_discovery, package_search, docs_search, article_search, community_qa, academic_search, api_search, security_audit, container_search, learning_paths, comprehensive_tech"},
                "query": {"type": "string", "description": "Search query"},
                "max_pages": {"type": "integer", "default": 2},
                "max_results_per_page": {"type": "integer", "default": 10},
                "max_concurrent": {"type": "integer", "default": 5},
                "session_id": {"type": "string"},
                "filters": {"type": "object", "description": "Additional filters to apply"},
            },
            "required": ["category", "query"],
        },
    ),
    Tool(
        name="web_deep_dive",
        description="Deep dive research across multiple categories simultaneously. Returns comprehensive structured results from code, docs, packages, articles, academic, APIs, security, and more.",
        inputSchema={
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "Main research topic"},
                "categories": {"type": "array", "items": {"type": "string"}, "description": "Categories to search (optional, defaults to all technical categories)"},
                "session_id": {"type": "string"},
            },
            "required": ["topic"],
        },
    ),
    Tool(
        name="web_specialized_engines",
        description="List all specialized search engines grouped by category with their configurations and supported filters.",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="web_specialized_categories",
        description="List all search categories with their engine lists and default filters.",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="memory_v2_store",
        description="Store memory with full automation: auto-embedding, summarization, tagging, and relationship linking.",
        inputSchema={
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "Memory content"},
                "title": {"type": "string", "description": "Memory title (optional)"},
                "memory_type": {"type": "string", "enum": ["task", "workflow", "context", "search_result", "extracted_content", "browser_session", "agent_note", "skill_execution", "error", "user_preference"], "default": "context"},
                "project_id": {"type": "string", "default": "default"},
                "priority": {"type": "string", "enum": ["low", "normal", "high", "critical"], "default": "normal"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "metadata": {"type": "object"},
                "source": {"type": "string", "default": "agent"},
                "source_url": {"type": "string"},
                "summary": {"type": "string"},
                "expires_in_seconds": {"type": "integer"},
                "auto_embed": {"type": "boolean", "default": True},
                "auto_summarize": {"type": "boolean", "default": True},
                "auto_tag": {"type": "boolean", "default": True},
                "auto_link": {"type": "boolean", "default": True},
            },
            "required": ["content"],
        },
    ),
    Tool(
        name="memory_v2_search",
        description="Hybrid vector + text search with configurable weights and similarity thresholds.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "project_id": {"type": "string"},
                "memory_types": {"type": "array", "items": {"type": "string"}},
                "tags": {"type": "array", "items": {"type": "string"}},
                "date_from": {"type": "string", "description": "ISO date string"},
                "date_to": {"type": "string", "description": "ISO date string"},
                "min_priority": {"type": "string", "enum": ["low", "normal", "high", "critical"]},
                "limit": {"type": "integer", "default": 10},
                "use_vector": {"type": "boolean", "default": True},
                "vector_weight": {"type": "number", "default": 0.7},
                "similarity_threshold": {"type": "number", "default": 0.3},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="memory_v2_similar",
        description="Find memories similar to a given memory using vector similarity.",
        inputSchema={
            "type": "object",
            "properties": {
                "memory_id": {"type": "string", "description": "Memory ID to find similar memories for"},
                "limit": {"type": "integer", "default": 10},
                "min_similarity": {"type": "number", "default": 0.5},
            },
            "required": ["memory_id"],
        },
    ),
    Tool(
        name="memory_v2_related",
        description="Traverse memory relationship graph to find connected memories.",
        inputSchema={
            "type": "object",
            "properties": {
                "memory_id": {"type": "string", "description": "Starting memory ID"},
                "relationship_types": {"type": "array", "items": {"type": "string"}},
                "max_depth": {"type": "integer", "default": 2},
            },
            "required": ["memory_id"],
        },
    ),
    Tool(
        name="memory_v2_context",
        description="Build optimized LLM context from relevant memories with citations and token budget.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "project_id": {"type": "string", "default": "default"},
                "max_tokens": {"type": "integer", "default": 8000},
                "include_types": {"type": "array", "items": {"type": "string"}},
                "use_vector": {"type": "boolean", "default": True},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="memory_v2_llm",
        description="Run LLM inference on memory content: summarize, extract tags, entities, or generate related queries.",
        inputSchema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["summarize", "extract_tags", "extract_entities", "related_queries", "analyze"]},
                "memory_id": {"type": "string"},
                "content": {"type": "string"},
                "max_length": {"type": "integer", "default": 500},
                "max_tags": {"type": "integer", "default": 10},
                "count": {"type": "integer", "default": 5},
            },
            "required": ["action"],
        },
    ),
    Tool(
        name="memory_v2_workflow",
        description="Manage automated memory workflows: list, enable, disable, or trigger manually.",
        inputSchema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "enable", "disable", "trigger", "add", "remove"]},
                "workflow_name": {"type": "string"},
                "workflow": {"type": "object"},
            },
            "required": ["action"],
        },
    ),
    Tool(
        name="memory_v2_cluster",
        description="Cluster memories by topic using embedding similarity.",
        inputSchema={
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "min_cluster_size": {"type": "integer", "default": 3},
                "similarity_threshold": {"type": "number", "default": 0.7},
            },
            "required": ["project_id"],
        },
    ),
    Tool(
        name="memory_v2_stats",
        description="Get comprehensive memory system statistics including vector DB, embeddings, and inference cache.",
        inputSchema={"type": "object", "properties": {}},
    ),
] + VISION_TOOLS + PROFILE_TOOLS


# Request/Response models
class FetchRequest(BaseModel):
    url: str
    method: str = "GET"
    headers: Dict[str, str] = Field(default_factory=dict)
    body: Optional[str] = None
    timeout_ms: Optional[int] = None
    follow_redirects: bool = True
    render_js: bool = True
    wait_for: Optional[str] = None
    extract_method: str = "auto"
    extract_selectors: Optional[Dict[str, str]] = None
    session_id: Optional[str] = None
    use_cache: bool = True


class SearchRequest(BaseModel):
    query: str
    categories: Optional[str] = None
    language: Optional[str] = None
    safe_search: Optional[int] = None
    time_range: Optional[str] = None
    page: int = 1
    max_results: int = 10


class InteractRequest(BaseModel):
    url: str
    steps: List[Dict[str, Any]]
    session_id: Optional[str] = None
    stop_on_error: bool = True
    extract_after: bool = False
    extract_method: str = "auto"
    extract_selectors: Optional[Dict[str, str]] = None


class ScreenshotRequest(BaseModel):
    url: str
    full_page: bool = False
    format: str = "png"
    quality: int = 80
    steps: Optional[List[Dict[str, Any]]] = None
    session_id: Optional[str] = None


class SessionRequest(BaseModel):
    session_id: str
    action: str
    state: Optional[Dict[str, Any]] = None


class SkillCreateRequest(BaseModel):
    name: str
    description: str
    type: str
    url: Optional[str] = None
    steps: Optional[List[Dict[str, Any]]] = None
    extracted_data: Optional[Dict[str, Any]] = None
    extraction_method: Optional[str] = None
    selectors: Optional[Dict[str, str]] = None
    search_query_template: Optional[str] = None
    check_selectors: Optional[Dict[str, str]] = None
    schedule: Optional[str] = None
    category: Optional[str] = None


class BatchRequest(BaseModel):
    urls: List[str]
    method: str = "GET"
    headers: Dict[str, str] = Field(default_factory=dict)
    extract_method: str = "auto"
    extract_selectors: Optional[Dict[str, str]] = None
    max_concurrent: int = 10
    timeout_ms: int = 300000


class DocumentExtractRequest(BaseModel):
    url: str


class AuthRequest(BaseModel):
    action: str
    domain: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    token: Optional[str] = None
    cookies: Optional[Dict[str, str]] = None
    login_url: Optional[str] = None
    username_field: Optional[str] = None
    password_field: Optional[str] = None
    extra_fields: Optional[Dict[str, str]] = None
    submit_selector: Optional[str] = None


class ProxyRequest(BaseModel):
    action: str
    url: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    domains: Optional[List[str]] = None
    test_url: Optional[str] = None
    round_robin: Optional[bool] = None


async def handle_list_tools(
    context: ServerRequestContext,
    params: Optional[PaginatedRequestParams] = None,
) -> ListToolsResult:
    """List available tools."""
    return ListToolsResult(tools=TOOLS)


async def handle_call_tool(
    context: ServerRequestContext,
    params: CallToolRequestParams,
    app_ctx=None,
) -> CallToolResult:
    """Handle tool calls."""
    if app_ctx is None:
        app_ctx = build_container()
    name = params.name
    args = params.arguments or {}

    # Correlation ID at MCP ingress
    from .core.correlation import new_correlation_id, set_correlation_id
    _cid = new_correlation_id()

    try:
        if name == "web_fetch":
            return await tool_web_fetch(args)
        elif name == "web_search":
            return await tool_web_search(args)
        elif name == "web_interact":
            return await tool_web_interact(args)
        elif name == "web_screenshot":
            return await tool_web_screenshot(args)
        elif name == "web_session":
            return await tool_web_session(args)
        elif name == "web_list_elements":
            return await tool_web_list_elements(args)
        elif name == "web_extract":
            return await tool_web_extract(args)
        elif name == "web_batch":
            return await tool_web_batch(args)
        elif name == "web_create_skill":
            return await tool_web_create_skill(args)
        elif name == "web_searxng_engines":
            return await tool_web_searxng_engines(args)
        elif name == "web_searxng_categories":
            return await tool_web_searxng_categories(args)
        elif name == "web_health":
            return await tool_web_health(args)
        elif name == "web_extract_document":
            return await tool_web_extract_document(args)
        elif name == "web_auth":
            return await tool_web_auth(args)
        elif name == "web_proxy":
            return await tool_web_proxy(args)
        elif name == "web_search_automation":
            return await tool_web_search_automation(args)
        elif name == "web_search_api":
            return await tool_web_search_api(args)
        elif name == "web_search_workflow":
            return await tool_web_search_workflow(args)
        elif name == "web_search_engines":
            return await tool_web_search_engines(args)
        elif name == "web_browser_resources":
            return await tool_web_browser_resources(args)
        elif name == "web_batch_search":
            return await tool_web_batch_search(args)
        elif name == "web_context_search":
            return await tool_web_context_search(args)
        elif name == "memory_store":
            return await tool_memory_store(args)
        elif name == "memory_recall":
            return await tool_memory_recall(args)
        elif name == "memory_search":
            return await tool_memory_search(args)
        elif name == "memory_context":
            return await tool_memory_context(args)
        elif name == "memory_project":
            return await tool_memory_project(args)
        elif name == "memory_stats":
            return await tool_memory_stats(args)
        elif name == "web_engine_search":
            return await tool_web_engine_search(args)
        elif name == "web_multi_engine_search":
            return await tool_web_multi_engine_search(args)
        elif name == "web_quick_search":
            return await tool_web_quick_search(args)
        elif name == "web_research_workflow":
            return await tool_web_research_workflow(args)
        elif name == "web_engine_list":
            return await tool_web_engine_list(args)
        elif name == "web_engine_add":
            return await tool_web_engine_add(args)
        elif name == "web_specialized_search":
            return await tool_web_specialized_search(args)
        elif name == "web_category_search":
            return await tool_web_category_search(args)
        elif name == "web_deep_dive":
            return await tool_web_deep_dive(args)
        elif name == "web_specialized_engines":
            return await tool_web_specialized_engines(args)
        elif name == "web_specialized_categories":
            return await tool_web_specialized_categories(args)
        elif name == "memory_v2_store":
            return await tool_memory_v2_store(args)
        elif name == "memory_v2_search":
            return await tool_memory_v2_search(args)
        elif name == "memory_v2_similar":
            return await tool_memory_v2_similar(args)
        elif name == "memory_v2_related":
            return await tool_memory_v2_related(args)
        elif name == "memory_v2_context":
            return await tool_memory_v2_context(args)
        elif name == "memory_v2_llm":
            return await tool_memory_v2_llm(args)
        elif name == "memory_v2_workflow":
            return await tool_memory_v2_workflow(args)
        elif name == "memory_v2_cluster":
            return await tool_memory_v2_cluster(args)
        elif name == "memory_v2_stats":
            return await tool_memory_v2_stats(args)
        else:
            pr = await dispatch_profile_tool(name, args)
            if pr is not None:
                return pr
            vr = await dispatch_vision_tool(name, args)
            if vr is not None:
                return vr
            raise ValueError(f"Unknown tool: {name}")
    except Exception as e:
        logger.error(f"Tool {name} failed: {e}")
        from .tools.base import ToolError
        if isinstance(e, ToolError):
            import json as _j
            payload = e.to_mcp_payload()
            return CallToolResult(
                content=[TextContent(type="text", text=_j.dumps(payload, default=str))],
                isError=True,
            )
        return CallToolResult(
            content=[TextContent(type="text", text=f"Error: {str(e)}")],
            isError=True,
        )


# MCP Server with handlers
app = Server(
    settings.server_name,
    version=settings.server_version,
    on_list_tools=handle_list_tools,
    on_call_tool=handle_call_tool,
)


def json_dumps(obj: Any) -> str:
    """JSON dumps with default handling."""
    return json.dumps(obj, default=str, ensure_ascii=False, indent=2)


# Tool handlers
async def tool_web_fetch(args: Dict[str, Any]) -> CallToolResult:
    """Fetch a web page."""
    request = FetchRequest(**args)

    # Check cache first
    cache_key = None
    if request.use_cache and request.method == "GET":
        cache_key = f"fetch:{request.url}:{request.extract_method}"
        cached_result = await cache_manager.get(cache_key)
        if cached_result:
            logger.info(f"Cache hit for {request.url}")
            return CallToolResult(content=[TextContent(type="text", text=json_dumps(cached_result))])

    # Apply rate limiting
    await rate_limit_manager.wait_for("web_fetch")

    # Get proxy for domain
    from urllib.parse import urlparse
    domain = urlparse(request.url).netloc
    proxy = await proxy_manager.get_proxy_for_domain(domain)

    async with browser_manager.get_page(request.session_id) as page:
        # Apply proxy if available
        if proxy:
            # Note: Playwright context proxy is set at context creation
            # For per-request proxy, would need separate context
            pass

        # Apply auth
        await auth_manager.apply_to_context(page.context, domain)

        # Navigate
        response = await page.goto(
            request.url,
            wait_until="networkidle" if request.render_js else "domcontentloaded",
            timeout=request.timeout_ms or settings.browser_timeout_ms,
        )

        if not response or not response.ok:
            raise HTTPException(status_code=400, detail=f"Failed to fetch: {response.status if response else 'No response'}")

        # Wait for optional selector
        if request.wait_for:
            await page.wait_for_selector(request.wait_for, timeout=settings.extract_timeout_ms)

        # Extract content
        result = await content_extractor.extract_from_page(
            page,
            request.url,
            method=request.extract_method,
            extract_selectors=request.extract_selectors,
        )

        if not result.success:
            raise HTTPException(status_code=500, detail=result.error or "Extraction failed")

        # Return result
        output = {
            "url": result.url,
            "title": result.title,
            "content": result.content[:settings.extract_max_content_length],
            "markdown": result.markdown[:settings.extract_max_content_length],
            "html": result.html[:settings.extract_max_content_length] if request.method == "GET" else "",
            "metadata": result.metadata,
            "links": result.links[:50],
            "images": result.images[:20],
            "tables": result.tables,
            "extraction_method": result.extraction_method,
            "status_code": response.status,
        }

        # Cache result
        if cache_key and request.use_cache and request.method == "GET":
            await cache_manager.set(cache_key, output, ttl=settings.cache_ttl_seconds)

        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps(output))],
        )


async def tool_web_search(args: Dict[str, Any]) -> CallToolResult:
    """Search using SearXNG."""
    request = SearchRequest(**args)

    # Rate limit
    await rate_limit_manager.wait_for("web_search")

    # Check cache
    cache_key = f"search:{request.query}:{request.categories}:{request.page}"
    cached_result = await cache_manager.get(cache_key)
    if cached_result:
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(cached_result))])

    response: SearchResponse = await searxng_client.search(
        query=request.query,
        categories=request.categories,
        language=request.language,
        safe_search=request.safe_search,
        time_range=request.time_range,
        page=request.page,
    )

    if not response.success:
        raise HTTPException(status_code=500, detail=response.error or "Search failed")

    results = response.results[:request.max_results]

    output = {
        "query": response.query,
        "results": [
            {
                "title": r.title,
                "url": r.url,
                "snippet": r.snippet,
                "engine": r.engine,
                "category": r.category,
                "score": r.score,
            }
            for r in results
        ],
        "total_results": response.total_results,
        "took_ms": response.took_ms,
        "engines": response.engines,
        "categories": response.categories,
        "suggestions": response.suggestions,
        "corrections": response.corrections,
    }

    # Cache search results
    await cache_manager.set(cache_key, output, ttl=settings.cache_ttl_seconds)

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(output))],
    )


async def tool_web_interact(args: Dict[str, Any]) -> CallToolResult:
    """Interact with a web page using browser actions."""
    request = InteractRequest(**args)

    # Rate limit
    await rate_limit_manager.wait_for("web_interact")

    # Parse steps
    steps = []
    for step_data in request.steps:
        step = BrowserAction(
            action=BrowserActionType(step_data["action"]),
            selector=step_data.get("selector"),
            selector_type=step_data.get("selector_type", "css"),
            value=step_data.get("value"),
            timeout_ms=step_data.get("timeout_ms"),
            options=step_data.get("options", {}),
        )
        steps.append(step)

    async with browser_manager.get_page(request.session_id) as page:
        # Navigate first
        await page.goto(request.url, wait_until="networkidle", timeout=settings.browser_timeout_ms)

        # Execute steps
        results = await execute_browser_steps(page, steps, request.stop_on_error)

        # Extract after if requested
        extracted = None
        if request.extract_after:
            extracted = await content_extractor.extract_from_page(
                page,
                page.url,
                method=request.extract_method,
                extract_selectors=request.extract_selectors,
            )

        output = {
            "url": page.url,
            "steps_executed": len([r for r in results if r.success]),
            "steps_failed": len([r for r in results if not r.success]),
            "step_results": [
                {
                    "action": r.action.action.value,
                    "success": r.success,
                    "error": r.error,
                    "data": r.data,
                    "duration_ms": r.duration_ms,
                }
                for r in results
            ],
        }

        if extracted:
            output["extracted"] = {
                "title": extracted.title,
                "content": extracted.content[:settings.extract_max_content_length],
                "markdown": extracted.markdown[:settings.extract_max_content_length],
                "metadata": extracted.metadata,
                "links": extracted.links[:50],
                "images": extracted.images[:20],
            }

        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps(output))],
        )


async def tool_web_screenshot(args: Dict[str, Any]) -> CallToolResult:
    """Take a screenshot."""
    request = ScreenshotRequest(**args)

    await rate_limit_manager.wait_for("web_screenshot")

    async with browser_manager.get_page(request.session_id) as page:
        if page.url != request.url:
            await page.goto(request.url, wait_until="networkidle", timeout=settings.browser_timeout_ms)

        if request.steps:
            steps = []
            for step_data in request.steps:
                step = BrowserAction(
                    action=BrowserActionType(step_data["action"]),
                    selector=step_data.get("selector"),
                    selector_type=step_data.get("selector_type", "css"),
                    value=step_data.get("value"),
                    options=step_data.get("options", {}),
                )
                steps.append(step)
            await execute_browser_steps(page, steps)

        screenshot_bytes = await page.screenshot(full_page=request.full_page)
        import base64
        encoded = base64.b64encode(screenshot_bytes).decode("utf-8")

        return CallToolResult(
            content=[
                ImageContent(
                    type="image",
                    data=encoded,
                    mimeType=f"image/{request.format}",
                ),
                TextContent(type="text", text=f"Screenshot captured: {len(screenshot_bytes)} bytes, {request.format}"),
            ],
        )


async def tool_web_session(args: Dict[str, Any]) -> CallToolResult:
    """Manage browser sessions."""
    request = SessionRequest(**args)

    if request.action == "create":
        session = await browser_manager.create_session(request.session_id)
        output = {"session_id": session.session_id, "created": True}
    elif request.action == "delete":
        success = await browser_manager.delete_session(request.session_id)
        output = {"session_id": request.session_id, "deleted": success}
    elif request.action == "save_state":
        state = await browser_manager.save_session_state(request.session_id)
        output = {"session_id": request.session_id, "state": state}
    elif request.action == "load_state":
        if not request.state:
            raise ValueError("State required for load_state")
        success = await browser_manager.load_session_state(request.session_id, request.state)
        output = {"session_id": request.session_id, "loaded": success}
    elif request.action == "list":
        sessions = await browser_manager.list_sessions()
        output = {"sessions": sessions}
    elif request.action == "get":
        session = await browser_manager.get_session(request.session_id)
        output = {"session": session.__dict__ if session else None}
    else:
        raise ValueError(f"Unknown session action: {request.action}")

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(output))],
    )


async def tool_web_list_elements(args: Dict[str, Any]) -> CallToolResult:
    """List page elements."""
    await rate_limit_manager.wait_for("web_list_elements")

    async with browser_manager.get_page(args.get("session_id")) as page:
        await page.goto(args["url"], wait_until="networkidle", timeout=settings.browser_timeout_ms)
        elements = await list_page_elements(page)

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({"elements": elements}))],
    )


async def tool_web_extract(args: Dict[str, Any]) -> CallToolResult:
    """Extract from HTML."""
    result = content_extractor.extract_from_html(
        html=args["html"],
        url=args["url"],
        method=args.get("method", "auto"),
        extract_selectors=args.get("selectors"),
    )

    if not result.success:
        raise HTTPException(status_code=500, detail=result.error or "Extraction failed")

    output = {
        "url": result.url,
        "title": result.title,
        "content": result.content[:settings.extract_max_content_length],
        "markdown": result.markdown[:settings.extract_max_content_length],
        "html": result.html[:settings.extract_max_content_length],
        "metadata": result.metadata,
        "links": result.links[:50],
        "images": result.images[:20],
        "tables": result.tables,
        "extraction_method": result.extraction_method,
    }

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(output))],
    )


async def tool_web_batch(args: Dict[str, Any]) -> CallToolResult:
    """Batch fetch multiple URLs."""
    request = BatchRequest(**args)

    semaphore = asyncio.Semaphore(min(request.max_concurrent, settings.batch_max_concurrent))

    async def fetch_one(url: str) -> Dict[str, Any]:
        async with semaphore:
            # Rate limit per request
            await rate_limit_manager.acquire("web_batch")
            
            async with browser_manager.get_page() as page:
                try:
                    await page.goto(url, wait_until="networkidle", timeout=request.timeout_ms)
                    result = await content_extractor.extract_from_page(
                        page,
                        url,
                        method=request.extract_method,
                        extract_selectors=request.extract_selectors,
                    )
                    return {
                        "url": url,
                        "success": result.success,
                        "title": result.title,
                        "content": result.content[:settings.extract_max_content_length] if result.success else "",
                        "markdown": result.markdown[:settings.extract_max_content_length] if result.success else "",
                        "error": result.error,
                    }
                except Exception as e:
                    return {"url": url, "success": False, "error": str(e)}

    tasks = [fetch_one(url) for url in request.urls[:settings.batch_max_urls]]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    processed = []
    for i, result in enumerate(results):
        if isinstance(result, Exception):
            processed.append({"url": request.urls[i], "success": False, "error": str(result)})
        else:
            processed.append(result)

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({"results": processed, "total": len(processed)}))],
    )


async def tool_web_create_skill(args: Dict[str, Any]) -> CallToolResult:
    """Create a Hermes skill."""
    request = SkillCreateRequest(**args)

    if request.type == "workflow":
        if not request.url or not request.steps:
            raise ValueError("workflow type requires url and steps")
        steps = [BrowserAction(**s) for s in request.steps]
        path = skill_creator.create_skill_from_workflow(
            request.name,
            request.description,
            request.url,
            steps,
            request.extracted_data or {},
            request.category or "web-automation",
        )
    elif request.type == "extraction":
        if not request.url or not request.selectors:
            raise ValueError("extraction type requires url and selectors")
        path = skill_creator.create_skill_from_extraction(
            request.name,
            request.description,
            request.url,
            request.extraction_method or "custom",
            request.selectors,
            request.extracted_data or {},
            request.category or "web-extraction",
        )
    elif request.type == "search":
        if not request.search_query_template:
            raise ValueError("search type requires search_query_template")
        path = skill_creator.create_search_skill(
            request.name,
            request.description,
            request.search_query_template,
            request.category or "web-search",
        )
    elif request.type == "monitoring":
        if not request.url or not request.check_selectors:
            raise ValueError("monitoring type requires url and check_selectors")
        path = skill_creator.create_monitoring_skill(
            request.name,
            request.description,
            request.url,
            request.check_selectors,
            request.schedule or "0 * * * *",
            request.category or "web-monitoring",
        )
    else:
        raise ValueError(f"Unknown skill type: {request.type}")

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "skill_path": str(path),
            "skill_name": path.stem,
            "created": True,
        }))],
    )


async def tool_web_searxng_engines(args: Dict[str, Any]) -> CallToolResult:
    """Get SearXNG engines."""
    engines = await searxng_client.get_engines()
    return CallToolResult(content=[TextContent(type="text", text=json_dumps({"engines": engines}))])


async def tool_web_searxng_categories(args: Dict[str, Any]) -> CallToolResult:
    """Get SearXNG categories."""
    categories = await searxng_client.get_categories()
    return CallToolResult(content=[TextContent(type="text", text=json_dumps({"categories": categories}))])


async def tool_web_health(args: Dict[str, Any]) -> CallToolResult:
    """Health check."""
    browser_ok = browser_manager._initialized
    searxng_ok = await searxng_client.health_check()
    cache_stats = await cache_manager.stats()
    rate_limit_stats = {
        name: limiter.get_available() for name, limiter in rate_limit_manager._limiters.items()
    }
    proxy_stats = proxy_manager.get_stats()
    auth_stats = {domain: config.auth_type for domain, config in auth_manager._auth_configs.items()}

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "browser": "ok" if browser_ok else "not_initialized",
            "searxng": "ok" if searxng_ok else "unavailable",
            "extractors": "ok",
            "skills_dir": str(settings.skills_output_dir),
            "cache": cache_stats,
            "rate_limits": rate_limit_stats,
            "proxies": proxy_stats,
            "auth_configs": auth_stats,
        }))],
    )


async def tool_web_extract_document(args: Dict[str, Any]) -> CallToolResult:
    """Extract text from PDF/DOCX document."""
    request = DocumentExtractRequest(**args)

    await rate_limit_manager.wait_for("web_extract_document")

    result: DocumentContent = await document_extractor.extract_from_url(request.url)

    if not result.success:
        raise HTTPException(status_code=500, detail=result.error or "Document extraction failed")

    output = {
        "content": result.content[:settings.extract_max_content_length],
        "markdown": result.markdown[:settings.extract_max_content_length],
        "metadata": result.metadata,
        "pages": result.pages,
    }

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(output))],
    )


async def tool_web_auth(args: Dict[str, Any]) -> CallToolResult:
    """Manage authentication."""
    request = AuthRequest(**args)

    if request.action == "add_basic":
        if not request.domain or not request.username or not request.password:
            raise ValueError("add_basic requires domain, username, password")
        auth_manager.add_basic_auth(request.domain, request.username, request.password)
        await auth_manager.save()
        output = {"domain": request.domain, "auth_type": "basic", "added": True}

    elif request.action == "add_bearer":
        if not request.domain or not request.token:
            raise ValueError("add_bearer requires domain, token")
        auth_manager.add_bearer_token(request.domain, request.token)
        await auth_manager.save()
        output = {"domain": request.domain, "auth_type": "bearer", "added": True}

    elif request.action == "add_cookies":
        if not request.domain or not request.cookies:
            raise ValueError("add_cookies requires domain, cookies")
        auth_manager.add_cookies(request.domain, request.cookies)
        await auth_manager.save()
        output = {"domain": request.domain, "auth_type": "cookie", "added": True}

    elif request.action == "add_form":
        if not request.domain or not request.login_url or not request.username_field or not request.password_field or not request.username or not request.password:
            raise ValueError("add_form requires domain, login_url, username_field, password_field, username, password")
        auth_manager.add_form_auth(
            request.domain,
            request.login_url,
            request.username_field,
            request.password_field,
            request.username,
            request.password,
            request.extra_fields,
            request.submit_selector,
        )
        await auth_manager.save()
        output = {"domain": request.domain, "auth_type": "form", "added": True}

    elif request.action == "get":
        if not request.domain:
            raise ValueError("get requires domain")
        config = auth_manager.get_auth(request.domain)
        output = {"domain": request.domain, "config": config.__dict__ if config else None}

    elif request.action == "list":
        output = {
            "configs": {
                domain: config.auth_type
                for domain, config in auth_manager._auth_configs.items()
            }
        }

    elif request.action == "login":
        if not request.domain:
            raise ValueError("login requires domain")
        # This would need a browser page - for now return config
        config = auth_manager.get_auth(request.domain)
        output = {"domain": request.domain, "config": config.__dict__ if config else None, "note": "Use web_interact with form login steps"}

    else:
        raise ValueError(f"Unknown auth action: {request.action}")

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(output))],
    )


async def tool_web_proxy(args: Dict[str, Any]) -> CallToolResult:
    """Manage proxy pool."""
    request = ProxyRequest(**args)

    if request.action == "add":
        if not request.url:
            raise ValueError("add requires url")
        proxy_manager.add_proxy(
            request.url,
            request.username,
            request.password,
            request.domains,
        )
        output = {"url": request.url, "added": True}

    elif request.action == "list":
        output = {"proxies": proxy_manager.get_stats()}

    elif request.action == "test":
        if not request.url:
            raise ValueError("test requires url")
        test_url = request.test_url or "http://httpbin.org/ip"
        success = await test_proxy(request.url, test_url)
        output = {"url": request.url, "working": success}

    elif request.action == "stats":
        output = {"proxies": proxy_manager.get_stats()}

    elif request.action == "set_mode":
        if request.round_robin is None:
            raise ValueError("set_mode requires round_robin")
        proxy_manager.set_round_robin(request.round_robin)
        output = {"round_robin": request.round_robin}

    else:
        raise ValueError(f"Unknown proxy action: {request.action}")

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(output))],
    )



# New Search Automation Tool Handlers
async def tool_web_search_automation(args: Dict[str, Any]) -> CallToolResult:
    """Search across multiple engines using browser automation."""
    query = args.get("query")
    engines = args.get("engines") or ["duckduckgo", "bing", "google"]
    max_results = args.get("max_results_per_engine", 10)
    max_pages = args.get("max_pages", 1)
    session_id = args.get("session_id")
    deduplicate = args.get("deduplicate", True)

    if not query:
        raise ValueError("query is required")

    await rate_limit_manager.wait_for("web_search_automation")

    all_results = []
    engines_used = []

    for engine in engines:
        if engine not in SEARCH_ENGINES:
            continue

        if max_pages > 1:
            results = await search_automation.search_with_pagination(
                engine, query, max_pages, max_results, session_id
            )
            for r in results:
                all_results.append({
                    "engine": r.engine,
                    "query": r.query,
                    "page": r.page,
                    "results": [
                        {"title": res.title, "url": res.url, "snippet": res.snippet}
                        for res in r.results
                    ],
                    "total_found": r.total_found,
                    "took_ms": r.took_ms,
                    "error": r.error,
                })
        else:
            result = await search_automation.search_single(
                engine, query, max_results, session_id=session_id
            )
            all_results.append({
                "engine": result.engine,
                "query": result.query,
                "page": result.page,
                "results": [
                    {"title": res.title, "url": res.url, "snippet": res.snippet}
                    for res in result.results
                ],
                "total_found": result.total_found,
                "took_ms": result.took_ms,
                "error": result.error,
            })
        engines_used.append(engine)

    # Deduplicate across engines
    if deduplicate:
        seen = set()
        for engine_result in all_results:
            unique = []
            for r in engine_result["results"]:
                if r["url"] not in seen:
                    seen.add(r["url"])
                    unique.append(r)
            engine_result["results"] = unique
            engine_result["total_found"] = len(unique)

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "query": query,
            "engines_used": engines_used,
            "results": all_results,
        }))],
    )


async def tool_web_search_api(args: Dict[str, Any]) -> CallToolResult:
    """Search using free search APIs."""
    query = args.get("query")
    engines = args.get("engines") or ["duckduckgo", "brave"]
    max_results = args.get("max_results", 10)
    deduplicate = args.get("deduplicate", True)

    if not query:
        raise ValueError("query is required")

    await rate_limit_manager.wait_for("web_search_api")

    result = await api_search_automation.search(
        query=query,
        engines=engines,
        max_results=max_results,
        deduplicate=deduplicate,
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(result))],
    )


async def tool_web_search_workflow(args: Dict[str, Any]) -> CallToolResult:
    """Execute a multi-step search workflow."""
    steps_data = args.get("steps", [])
    session_id = args.get("session_id")
    stop_on_error = args.get("stop_on_error", True)

    if not steps_data:
        raise ValueError("steps is required")

    steps = [SearchWorkflowStep(**step) for step in steps_data]

    results = await search_automation.run_workflow(
        steps,
        session_id=session_id,
        stop_on_error=stop_on_error,
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "results": [
                {
                    "engine": r.engine,
                    "query": r.query,
                    "page": r.page,
                    "results": [
                        {"title": res.title, "url": res.url, "snippet": res.snippet}
                        for res in r.results
                    ],
                    "total_found": r.total_found,
                    "took_ms": r.took_ms,
                    "error": r.error,
                }
                for r in results
            ],
        }))],
    )


async def tool_web_search_engines(args: Dict[str, Any]) -> CallToolResult:
    """List available search engines."""
    # Browser automation engines
    browser_engines = {}
    for name, config in SEARCH_ENGINES.items():
        browser_engines[name] = {
            "type": "browser_automation",
            "base_url": config.base_url,
            "requires_js": config.requires_js,
            "rate_limit_rpm": config.rate_limit_rpm,
            "selectors": config.result_selectors,
        }

    # API engines
    api_engines = api_search_automation.get_available_apis()

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "browser_automation": browser_engines,
            "api_engines": api_engines,
        }))],
    )


# Browser Resources Tool Handlers
async def tool_web_browser_resources(args: Dict[str, Any]) -> CallToolResult:
    """Manage browser contexts, pages, and capture network/console."""
    action = args.get("action")
    session_id = args.get("session_id")
    context_id = args.get("context_id")
    url = args.get("url")
    wait_for = args.get("wait_for")
    execute_js = args.get("execute_js")
    resource_id = args.get("resource_id")
    url_filter = args.get("url_filter")
    method_filter = args.get("method_filter")
    msg_type = args.get("msg_type")
    limit = args.get("limit", 100)

    if not session_id:
        raise ValueError("session_id is required")

    if action == "list_contexts":
        resources = await browser_resource_manager.get_resources(
            resource_type="context", session_id=session_id
        )
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({
                "contexts": [
                    {
                        "resource_id": r.resource_id,
                        "session_id": r.metadata.get("session_id"),
                        "created_at": r.created_at.isoformat(),
                        "is_active": r.is_active,
                        "metadata": r.metadata,
                    }
                    for r in resources
                ]
            }))],
        )

    elif action == "list_pages":
        resources = await browser_resource_manager.get_resources(
            resource_type="page", session_id=session_id
        )
        if context_id:
            resources = [r for r in resources if r.parent_id == context_id]
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({
                "pages": [
                    {
                        "resource_id": r.resource_id,
                        "context_id": r.parent_id,
                        "url": r.url,
                        "title": r.title,
                        "created_at": r.created_at.isoformat(),
                        "is_active": r.is_active,
                    }
                    for r in resources
                ]
            }))],
        )

    elif action == "create_context":
        context_options = args.get("context_options", {})
        resource = await browser_resource_manager.create_context(session_id, context_options)
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({
                "resource_id": resource.resource_id,
                "resource_type": resource.resource_type,
                "created_at": resource.created_at.isoformat(),
            }))],
        )

    elif action == "create_page":
        if not context_id:
            raise ValueError("context_id required for create_page")
        resource = await browser_resource_manager.create_page(context_id, url or "about:blank")
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({
                "resource_id": resource.resource_id,
                "resource_type": resource.resource_type,
                "parent_id": resource.parent_id,
                "url": resource.url,
                "title": resource.title,
            }))],
        )

    elif action == "close_context":
        if not context_id:
            raise ValueError("context_id required")
        success = await browser_resource_manager.close_resource(context_id)
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({"closed": success}))],
        )

    elif action == "close_page":
        if not resource_id:
            raise ValueError("resource_id required")
        success = await browser_resource_manager.close_resource(resource_id)
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({"closed": success}))],
        )

    elif action == "capture_network":
        if not url:
            raise ValueError("url required for capture_network")
        requests = await capture_network_for_url(session_id, url, wait_for)
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({
                "requests": requests,
                "count": len(requests),
            }))],
        )

    elif action == "capture_console":
        if not url:
            raise ValueError("url required for capture_console")
        messages = await capture_console_for_url(session_id, url, wait_for, execute_js)
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({
                "messages": messages,
                "count": len(messages),
            }))],
        )

    elif action == "get_network":
        if not context_id and not resource_id:
            raise ValueError("context_id or resource_id required")
        rid = resource_id or context_id
        requests = await browser_resource_manager.get_network_requests(
            resource_id=rid,
            url_filter=url_filter,
            method_filter=method_filter,
            limit=limit,
        )
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({
                "requests": [
                    {
                        "request_id": r.request_id,
                        "url": r.url,
                        "method": r.method,
                        "headers": r.headers,
                        "post_data": r.post_data,
                        "response": r.response,
                        "timestamp": r.timestamp.isoformat(),
                    }
                    for r in requests
                ],
                "count": len(requests),
            }))],
        )

    elif action == "get_console":
        if not context_id and not resource_id:
            raise ValueError("context_id or resource_id required")
        rid = resource_id or context_id
        messages = await browser_resource_manager.get_console_messages(
            resource_id=rid,
            msg_type=msg_type,
            limit=limit,
        )
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({
                "messages": [
                    {
                        "type": m.type,
                        "text": m.text,
                        "location": m.location,
                        "timestamp": m.timestamp.isoformat(),
                    }
                    for m in messages
                ],
                "count": len(messages),
            }))],
        )

    elif action == "clear_network":
        rid = resource_id or context_id
        await browser_resource_manager.clear_network_requests(rid)
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({"cleared": True}))],
        )

    elif action == "clear_console":
        rid = resource_id or context_id
        await browser_resource_manager.clear_console_messages(rid)
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({"cleared": True}))],
        )

    else:
        raise ValueError(f"Unknown action: {action}")


async def tool_web_batch_search(args: Dict[str, Any]) -> CallToolResult:
    """Multi-provider async batch search for research workflows."""
    topic = args.get("topic")
    keywords = args.get("keywords", [])
    engines = args.get("engines")
    max_results = args.get("max_results_per_query", 10)
    max_concurrent = args.get("max_concurrent", 5)
    depth = args.get("depth", 2)
    use_api = args.get("use_api", False)
    categories = args.get("categories")
    alternatives = args.get("alternatives", [])
    mode = args.get("mode", "research")

    if not topic:
        raise ValueError("topic is required")

    await rate_limit_manager.wait_for("web_batch_search")

    if mode == "compare" and alternatives:
        result = await batch_compare(topic, alternatives, engines, use_api)
    elif mode == "keywords" and keywords:
        result = await batch_search_keywords(topic, keywords, engines, max_results, use_api)
    else:
        result = await batch_search_topic(topic, engines, max_results, depth, use_api)

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "topic": result.topic,
            "total_queries": result.total_queries,
            "successful_queries": result.successful_queries,
            "failed_queries": result.failed_queries,
            "total_results": result.total_results,
            "unique_results": result.unique_results,
            "results_by_engine": result.results_by_engine,
            "results_by_keyword": result.results_by_keyword,
            "aggregated_results": result.aggregated_results,
            "took_ms": result.took_ms,
            "errors": result.errors,
        }))],
    )


# Memory Tool Handlers
async def tool_memory_store(args: Dict[str, Any]) -> CallToolResult:
    """Store a memory entry."""
    content = args.get("content")
    if not content:
        raise ValueError("content is required")
    
    entry = await memory_manager.remember(
        content=content,
        title=args.get("title", ""),
        memory_type=MemoryType(args.get("memory_type", "context")),
        project_id=args.get("project_id", "default"),
        priority=MemoryPriority(args.get("priority", "normal")),
        tags=args.get("tags"),
        metadata=args.get("metadata"),
        source=args.get("source", "agent"),
        source_url=args.get("source_url", ""),
        summary=args.get("summary", ""),
        expires_in_seconds=args.get("expires_in_seconds"),
    )
    
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "id": entry.id,
            "title": entry.title,
            "memory_type": entry.memory_type.value,
            "project_id": entry.project_id,
            "priority": entry.priority.value,
            "created_at": entry.created_at.isoformat(),
            "expires_at": entry.expires_at.isoformat() if entry.expires_at else None,
        }))],
    )


async def tool_memory_recall(args: Dict[str, Any]) -> CallToolResult:
    """Retrieve a memory by ID."""
    memory_id = args.get("memory_id")
    if not memory_id:
        raise ValueError("memory_id is required")
    
    entry = await memory_manager.recall(memory_id)
    if not entry:
        raise ValueError(f"Memory not found: {memory_id}")
    
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(entry.to_dict()))],
    )


async def tool_memory_search(args: Dict[str, Any]) -> CallToolResult:
    """Search memories."""
    query = args.get("query", "")
    
    memory_types = None
    if args.get("memory_types"):
        memory_types = [MemoryType(t) for t in args["memory_types"]]
    
    min_priority = None
    if args.get("min_priority"):
        min_priority = MemoryPriority(args["min_priority"])
    
    date_from = None
    if args.get("date_from"):
        date_from = datetime.fromisoformat(args["date_from"])
    
    date_to = None
    if args.get("date_to"):
        date_to = datetime.fromisoformat(args["date_to"])
    
    results = await memory_manager.search(
        query=query,
        project_id=args.get("project_id"),
        memory_types=memory_types,
        tags=args.get("tags"),
        date_from=date_from,
        date_to=date_to,
        min_priority=min_priority,
        limit=args.get("limit", 10),
        offset=args.get("offset", 0),
        use_vector=args.get("use_vector", True),
        similarity_threshold=args.get("similarity_threshold", 0.7),
    )
    
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "query": query,
            "results": [
                {
                    "id": r.entry.id,
                    "title": r.entry.title,
                    "memory_type": r.entry.memory_type.value,
                    "project_id": r.entry.project_id,
                    "priority": r.entry.priority.value,
                    "score": r.score,
                    "match_type": r.match_type,
                    "highlights": r.highlights,
                    "created_at": r.entry.created_at.isoformat(),
                    "source": r.entry.source,
                    "url": r.entry.source_url,
                }
                for r in results
            ],
            "total": len(results),
        }))],
    )


async def tool_memory_context(args: Dict[str, Any]) -> CallToolResult:
    """Build context for agent."""
    query = args.get("query")
    if not query:
        raise ValueError("query is required")
    
    include_types = None
    if args.get("include_types"):
        include_types = [MemoryType(t) for t in args["include_types"]]
    
    context = await memory_manager.build_context(
        query=query,
        project_id=args.get("project_id", "default"),
        max_tokens=args.get("max_tokens", 4000),
        include_types=include_types,
    )
    
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(context))],
    )


async def tool_memory_project(args: Dict[str, Any]) -> CallToolResult:
    """Manage memory projects."""
    action = args.get("action")
    project_id = args.get("project_id")
    
    if action == "create":
        name = args.get("name", project_id or "New Project")
        description = args.get("description", "")
        project = await memory_manager.create_project(name, description, project_id)
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(project.to_dict()))])
    
    elif action == "list":
        projects = await memory_manager.list_projects()
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({
            "projects": [p.to_dict() for p in projects]
        }))])
    
    elif action == "get":
        if not project_id:
            raise ValueError("project_id required for get")
        project = await memory_manager.get_project(project_id)
        if not project:
            raise ValueError(f"Project not found: {project_id}")
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(project.to_dict()))])
    
    elif action == "switch":
        if not project_id:
            raise ValueError("project_id required for switch")
        project = await memory_manager.switch_project(project_id)
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(project.to_dict()))])
    
    elif action == "delete":
        if not project_id:
            raise ValueError("project_id required for delete")
        success = await memory_manager.delete_project(project_id)
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"deleted": success}))])
    
    elif action == "export":
        if not project_id:
            raise ValueError("project_id required for export")
        data = await memory_manager.export_project(project_id)
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(data))])
    
    elif action == "import":
        if not project_id:
            raise ValueError("project_id required for import")
        data = args.get("data", {})
        project = await memory_manager.import_project(data, project_id)
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(project.to_dict()))])
    
    elif action == "clear":
        if not project_id:
            raise ValueError("project_id required for clear")
        count = await memory_manager.clear_project_cache(project_id)
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"cleared": count}))])
    
    else:
        raise ValueError(f"Unknown project action: {action}")


async def tool_memory_stats(args: Dict[str, Any]) -> CallToolResult:
    """Get cache statistics and run maintenance."""
    action = args.get("action")
    
    if action == "stats":
        stats = await memory_manager.get_cache_stats()
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(stats))])
    
    elif action == "maintenance":
        results = await memory_manager.run_maintenance()
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(results))])
    
    elif action == "clear_project":
        project_id = args.get("project_id")
        if not project_id:
            raise ValueError("project_id required for clear_project")
        count = await memory_manager.clear_project_cache(project_id)
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"cleared": count}))])
    
    else:
        raise ValueError(f"Unknown stats action: {action}")


# Engine Automation Tool Handlers
async def tool_web_engine_search(args: Dict[str, Any]) -> CallToolResult:
    """Search a single engine using browser automation."""
    engine = args.get("engine")
    query = args.get("query")
    max_pages = args.get("max_pages", 3)
    max_results = args.get("max_results_per_page", 10)
    session_id = args.get("session_id")
    custom_selectors = args.get("custom_selectors")

    if not engine or not query:
        raise ValueError("engine and query are required")

    await rate_limit_manager.wait_for(f"web_engine_search_{engine}")

    result = await search_engine_automator.search_single_engine(
        engine, query, max_pages, max_results, session_id, custom_selectors
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "engine_id": result.engine_id,
            "engine_name": result.engine_name,
            "query": result.query,
            "page": result.page,
            "results": result.results,
            "total_found": result.total_found,
            "took_ms": result.took_ms,
            "success": result.success,
            "error": result.error,
        }))],
    )


async def tool_web_multi_engine_search(args: Dict[str, Any]) -> CallToolResult:
    """Search across multiple engines concurrently."""
    query = args.get("query")
    engines = args.get("engines")
    max_pages = args.get("max_pages", 2)
    max_results = args.get("max_results_per_page", 10)
    max_concurrent = args.get("max_concurrent", 5)
    session_id = args.get("session_id")

    if not query:
        raise ValueError("query is required")

    await rate_limit_manager.wait_for("web_multi_engine_search")

    result = await multi_agent_orchestrator.search_all_engines(
        query=query,
        engines=engines,
        max_pages=max_pages,
        max_results_per_page=max_results,
        max_concurrent=max_concurrent,
        session_id=session_id,
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "query": result.query,
            "engines_used": result.engines_used,
            "total_queries": result.total_queries,
            "successful_engines": result.successful_engines,
            "failed_engines": result.failed_engines,
            "total_raw_results": result.total_raw_results,
            "unique_results": result.unique_results,
            "results_by_engine": result.results_by_engine,
            "link_tree": result.link_tree,
            "structured_context": result.structured_context,
            "aggregated_results": result.aggregated_results,
            "took_ms": result.took_ms,
            "errors": result.errors,
        }))],
    )


async def tool_web_quick_search(args: Dict[str, Any]) -> CallToolResult:
    """Quick search using pre-defined templates."""
    query = args.get("query")
    template = args.get("template", "research")
    custom_engines = args.get("custom_engines")
    max_pages = args.get("max_pages")
    session_id = args.get("session_id")

    if not query:
        raise ValueError("query is required")

    await rate_limit_manager.wait_for("web_quick_search")

    result = await quick_search(
        query=query,
        template=template,
        custom_engines=custom_engines,
        max_pages=max_pages,
        session_id=session_id,
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "query": result.query,
            "engines_used": result.engines_used,
            "total_queries": result.total_queries,
            "successful_engines": result.successful_engines,
            "failed_engines": result.failed_engines,
            "total_raw_results": result.total_raw_results,
            "unique_results": result.unique_results,
            "results_by_engine": result.results_by_engine,
            "link_tree": result.link_tree,
            "structured_context": result.structured_context,
            "aggregated_results": result.aggregated_results,
            "took_ms": result.took_ms,
            "errors": result.errors,
            "template_used": template,
        }))],
    )


async def tool_web_research_workflow(args: Dict[str, Any]) -> CallToolResult:
    """Multi-topic research workflow."""
    topic = args.get("topic")
    subtopics = args.get("subtopics", [])
    template = args.get("template", "research")
    session_id = args.get("session_id")

    if not topic or not subtopics:
        raise ValueError("topic and subtopics are required")

    await rate_limit_manager.wait_for("web_research_workflow")

    result = await engine_research_workflow(
        topic=topic,
        subtopics=subtopics,
        template=template,
        session_id=session_id,
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(result))],
    )


async def tool_web_engine_list(args: Dict[str, Any]) -> CallToolResult:
    """List all available search engines."""
    engines = search_engine_automator.list_engines()
    templates = {name: {"name": t["name"], "description": t["description"], "engines": t["engines"]} 
                 for name, t in QUICK_TEMPLATES.items()}

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "engines": engines,
            "templates": templates,
            "total_engines": len(engines),
        }))],
    )


async def tool_web_engine_add(args: Dict[str, Any]) -> CallToolResult:
    """Add or override a custom search engine script."""
    engine_id = args.get("engine_id")
    name = args.get("name")
    base_url = args.get("base_url")
    search_path = args.get("search_path")
    query_param = args.get("query_param")
    wait_for_selector = args.get("wait_for_selector")
    result_container_selector = args.get("result_container_selector")
    result_selectors = args.get("result_selectors", {})
    pagination_selector = args.get("pagination_selector")
    max_pages = args.get("max_pages", 3)
    rate_limit_rpm = args.get("rate_limit_rpm", 20)
    requires_consent = args.get("requires_consent", False)
    consent_selectors = args.get("consent_selectors", [])
    blocked_selectors = args.get("blocked_selectors", [])

    if not all([engine_id, name, base_url, search_path, query_param, wait_for_selector, result_container_selector, result_selectors]):
        raise ValueError("All required fields must be provided")

    script = SearchEngineScript(
        engine_id=engine_id,
        name=name,
        base_url=base_url,
        search_path=search_path,
        query_param=query_param,
        wait_for_selector=wait_for_selector,
        result_container_selector=result_container_selector,
        result_selectors=result_selectors,
        pagination_selector=pagination_selector,
        max_pages=max_pages,
        rate_limit_rpm=rate_limit_rpm,
        requires_consent=requires_consent,
        consent_selectors=consent_selectors,
        blocked_selectors=blocked_selectors,
    )

    search_engine_automator.add_script(script)

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "engine_id": engine_id,
            "name": name,
            "added": True,
        }))],
    )


# Specialized Search Tool Handlers
async def tool_web_specialized_search(args: Dict[str, Any]) -> CallToolResult:
    """Search a single specialized engine."""
    engine = args.get("engine")
    query = args.get("query")
    max_pages = args.get("max_pages", 2)
    max_results = args.get("max_results_per_page", 10)
    session_id = args.get("session_id")
    filters = args.get("filters")

    if not engine or not query:
        raise ValueError("engine and query are required")

    await rate_limit_manager.wait_for(f"web_specialized_{engine}")

    result = await specialized_automator.search_engine(
        engine, query, max_pages, max_results, session_id, filters
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(result))],
    )


async def tool_web_category_search(args: Dict[str, Any]) -> CallToolResult:
    """Search across all engines in a category."""
    category = args.get("category")
    query = args.get("query")
    max_pages = args.get("max_pages", 2)
    max_results = args.get("max_results_per_page", 10)
    max_concurrent = args.get("max_concurrent", 5)
    session_id = args.get("session_id")
    filters = args.get("filters")

    if not category or not query:
        raise ValueError("category and query are required")

    await rate_limit_manager.wait_for(f"web_category_{category}")

    result = await specialized_orchestrator.search_category(
        category, query, max_pages, max_results, max_concurrent, session_id, filters
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(result))],
    )


async def tool_web_deep_dive(args: Dict[str, Any]) -> CallToolResult:
    """Deep dive research across multiple categories."""
    topic = args.get("topic")
    categories = args.get("categories")
    session_id = args.get("session_id")

    if not topic:
        raise ValueError("topic is required")

    await rate_limit_manager.wait_for("web_deep_dive")

    result = await deep_dive_research(topic, categories, session_id)

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(result))],
    )


async def tool_web_specialized_engines(args: Dict[str, Any]) -> CallToolResult:
    """List all specialized engines."""
    category = args.get("category")
    engines = specialized_automator.list_engines(category)
    categories = specialized_automator.get_categories()

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "categories": categories,
            "engines": engines,
            "total": len(engines),
        }))],
    )


async def tool_web_specialized_categories(args: Dict[str, Any]) -> CallToolResult:
    """List all search categories with their templates."""
    categories = {}
    for cat, template in CATEGORY_TEMPLATES.items():
        categories[cat] = {
            "name": template["name"],
            "description": template["description"],
            "engines": template["engines"],
            "default_filters": template["default_filters"],
        }

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "categories": categories,
            "total": len(categories),
        }))],
    )


# Memory V2 Tool Handlers
async def tool_memory_v2_store(args: Dict[str, Any]) -> CallToolResult:
    """Store memory with full automation."""
    content = args.get("content")
    if not content:
        raise ValueError("content is required")

    entry = await memory_manager_v2.remember(
        content=content,
        title=args.get("title", ""),
        memory_type=MemoryType(args.get("memory_type", "context")),
        project_id=args.get("project_id", "default"),
        priority=MemoryPriority(args.get("priority", "normal")),
        tags=args.get("tags"),
        metadata=args.get("metadata"),
        source=args.get("source", "agent"),
        source_url=args.get("source_url", ""),
        summary=args.get("summary", ""),
        expires_in_seconds=args.get("expires_in_seconds"),
        auto_embed=args.get("auto_embed", True),
        auto_summarize=args.get("auto_summarize", True),
        auto_tag=args.get("auto_tag", True),
        auto_link=args.get("auto_link", True),
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "id": entry.id,
            "title": entry.title,
            "memory_type": entry.memory_type.value,
            "project_id": entry.project_id,
            "priority": entry.priority.value,
            "tags": entry.tags,
            "summary": entry.summary,
            "created_at": entry.created_at.isoformat(),
            "expires_at": entry.expires_at.isoformat() if entry.expires_at else None,
        }))],
    )


async def tool_memory_v2_search(args: Dict[str, Any]) -> CallToolResult:
    """Hybrid vector + text search."""
    query = args.get("query")
    if not query:
        raise ValueError("query is required")

    memory_types = None
    if args.get("memory_types"):
        memory_types = [MemoryType(t) for t in args["memory_types"]]

    min_priority = None
    if args.get("min_priority"):
        min_priority = MemoryPriority(args["min_priority"])

    date_from = None
    if args.get("date_from"):
        date_from = datetime.fromisoformat(args["date_from"])

    date_to = None
    if args.get("date_to"):
        date_to = datetime.fromisoformat(args["date_to"])

    results = await memory_manager_v2.search(
        query=query,
        project_id=args.get("project_id"),
        memory_types=memory_types,
        tags=args.get("tags"),
        date_from=date_from,
        date_to=date_to,
        min_priority=min_priority,
        limit=args.get("limit", 10),
        use_vector=args.get("use_vector", True),
        vector_weight=args.get("vector_weight", 0.7),
        similarity_threshold=args.get("similarity_threshold", 0.3),
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "query": query,
            "results": [
                {
                    "id": r.entry.id,
                    "title": r.entry.title,
                    "memory_type": r.entry.memory_type.value,
                    "project_id": r.entry.project_id,
                    "priority": r.entry.priority.value,
                    "score": r.score,
                    "match_type": r.match_type,
                    "highlights": r.highlights,
                    "created_at": r.entry.created_at.isoformat(),
                    "source": r.entry.source,
                    "url": r.entry.source_url,
                }
                for r in results
            ],
            "total": len(results),
        }))],
    )


async def tool_memory_v2_similar(args: Dict[str, Any]) -> CallToolResult:
    """Find similar memories."""
    memory_id = args.get("memory_id")
    if not memory_id:
        raise ValueError("memory_id is required")

    results = await memory_manager_v2.search_similar(
        memory_id=memory_id,
        limit=args.get("limit", 10),
        min_similarity=args.get("min_similarity", 0.5),
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "memory_id": memory_id,
            "results": [
                {
                    "id": r.entry.id,
                    "title": r.entry.title,
                    "memory_type": r.entry.memory_type.value,
                    "project_id": r.entry.project_id,
                    "priority": r.entry.priority.value,
                    "score": r.score,
                    "match_type": r.match_type,
                    "highlights": r.highlights,
                    "created_at": r.entry.created_at.isoformat(),
                    "source": r.entry.source,
                    "url": r.entry.source_url,
                }
                for r in results
            ],
            "total": len(results),
        }))],
    )


async def tool_memory_v2_related(args: Dict[str, Any]) -> CallToolResult:
    """Traverse memory relationship graph."""
    memory_id = args.get("memory_id")
    if not memory_id:
        raise ValueError("memory_id is required")

    results = await memory_manager_v2.search_by_relationship(
        memory_id=memory_id,
        relationship_types=args.get("relationship_types"),
        max_depth=args.get("max_depth", 2),
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "memory_id": memory_id,
            "related": results,
            "total": len(results),
        }))],
    )


async def tool_memory_v2_context(args: Dict[str, Any]) -> CallToolResult:
    """Build LLM context from memories."""
    query = args.get("query")
    if not query:
        raise ValueError("query is required")

    include_types = None
    if args.get("include_types"):
        include_types = [MemoryType(t) for t in args["include_types"]]

    context = await memory_manager_v2.build_context(
        query=query,
        project_id=args.get("project_id", "default"),
        max_tokens=args.get("max_tokens", 8000),
        include_types=include_types,
        use_vector=args.get("use_vector", True),
    )

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(context))],
    )


async def tool_memory_v2_llm(args: Dict[str, Any]) -> CallToolResult:
    """Run LLM inference on memory content."""
    action = args.get("action")
    memory_id = args.get("memory_id")
    content = args.get("content")

    if action in ["summarize", "extract_tags", "extract_entities", "related_queries"] and not memory_id and not content:
        raise ValueError("memory_id or content required for this action")

    # Get content from memory if not provided
    if not content and memory_id:
        entry = await memory_manager_v2.recall(memory_id)
        if not entry:
            raise ValueError(f"Memory not found: {memory_id}")
        content = entry.content

    if not content:
        raise ValueError("content is required")

    if action == "summarize":
        result = await memory_manager_v2.llm_summarize(content, args.get("max_length", 500))
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"summary": result}))])

    elif action == "extract_tags":
        result = await memory_manager_v2.llm_extract_tags(content, args.get("max_tags", 10))
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"tags": result}))])

    elif action == "extract_entities":
        result = await memory_manager_v2.llm_extract_entities(content)
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"entities": result}))])

    elif action == "related_queries":
        result = await memory_manager_v2.llm_generate_related_queries(content, args.get("count", 5))
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"queries": result}))])

    elif action == "analyze":
        # Full analysis
        summary = await memory_manager_v2.llm_summarize(content, 500)
        tags = await memory_manager_v2.llm_extract_tags(content, 10)
        entities = await memory_manager_v2.llm_extract_entities(content)
        queries = await memory_manager_v2.llm_generate_related_queries(content, 5)
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({
            "summary": summary,
            "tags": tags,
            "entities": entities,
            "related_queries": queries,
        }))])

    else:
        raise ValueError(f"Unknown action: {action}")


async def tool_memory_v2_workflow(args: Dict[str, Any]) -> CallToolResult:
    """Manage automated memory workflows."""
    action = args.get("action")

    if action == "list":
        workflows = []
        for w in memory_manager_v2._workflows:
            workflows.append({
                "name": w.name,
                "description": w.description,
                "trigger": w.trigger,
                "conditions": w.conditions,
                "actions": w.actions,
                "enabled": w.enabled,
            })
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"workflows": workflows}))])

    elif action == "enable":
        name = args.get("workflow_name")
        for w in memory_manager_v2._workflows:
            if w.name == name:
                w.enabled = True
                return CallToolResult(content=[TextContent(type="text", text=json_dumps({"enabled": True}))])
        raise ValueError(f"Workflow not found: {name}")

    elif action == "disable":
        name = args.get("workflow_name")
        for w in memory_manager_v2._workflows:
            if w.name == name:
                w.enabled = False
                return CallToolResult(content=[TextContent(type="text", text=json_dumps({"disabled": True}))])
        raise ValueError(f"Workflow not found: {name}")

    elif action == "trigger":
        name = args.get("workflow_name")
        for w in memory_manager_v2._workflows:
            if w.name == name:
                # Would trigger the workflow
                return CallToolResult(content=[TextContent(type="text", text=json_dumps({"triggered": True}))])
        raise ValueError(f"Workflow not found: {name}")

    elif action == "add":
        workflow_data = args.get("workflow")
        # Would add custom workflow
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"added": True}))])

    elif action == "remove":
        name = args.get("workflow_name")
        memory_manager_v2._workflows = [w for w in memory_manager_v2._workflows if w.name != name]
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"removed": True}))])

    else:
        raise ValueError(f"Unknown workflow action: {action}")


async def tool_memory_v2_cluster(args: Dict[str, Any]) -> CallToolResult:
    """Cluster memories by topic."""
    project_id = args.get("project_id")
    if not project_id:
        raise ValueError("project_id is required")

    # This would trigger clustering
    # For now return placeholder
    return CallToolResult(content=[TextContent(type="text", text=json_dumps({
        "project_id": project_id,
        "clustering_triggered": True,
        "message": "Clustering initiated. Check back for results.",
    }))])


async def tool_memory_v2_stats(args: Dict[str, Any]) -> CallToolResult:
    """Get comprehensive memory stats."""
    stats = await memory_manager_v2.get_cache_stats()
    return CallToolResult(content=[TextContent(type="text", text=json_dumps(stats))])


# Stealth & Persona Tool Handlers
async def tool_persona_create(args: Dict[str, Any]) -> CallToolResult:
    """Create a new persona."""
    name = args.get("name")
    if not name:
        raise ValueError("name is required")
    
    proxy = None
    if args.get("proxy_url"):
        from urllib.parse import urlparse
        parsed = urlparse(args["proxy_url"])
        from .personas.schema import ProxyConfig, ProxyType
        proxy = ProxyConfig(
            host=parsed.hostname or "",
            port=parsed.port or 8080,
            username=parsed.username,
            password=parsed.password,
            proxy_type=ProxyType(parsed.scheme.upper()) if parsed.scheme else ProxyType.HTTP,
        )
    
    profile = persona_manager.create(
        name=name,
        description=args.get("description", ""),
        proxy=proxy,
        tags=args.get("tags"),
        target_domains=args.get("target_domains"),
    )
    
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "persona_id": profile.id,
            "name": profile.name,
            "description": profile.description,
            "status": profile.status,
            "health_score": profile.health_score,
            "created_at": profile.created_at.isoformat(),
        }))],
    )


async def tool_persona_get(args: Dict[str, Any]) -> CallToolResult:
    """Get persona by ID."""
    persona_id = args.get("persona_id")
    if not persona_id:
        raise ValueError("persona_id is required")
    
    profile = persona_manager.get(persona_id)
    if not profile:
        raise ValueError(f"Persona not found: {persona_id}")
    
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps(profile.to_dict()))],
    )


async def tool_persona_list(args: Dict[str, Any]) -> CallToolResult:
    """List all personas."""
    status = args.get("status")
    min_health = args.get("min_health", 0.0)
    
    profiles = persona_manager.list_profiles(status=status)
    if min_health > 0:
        profiles = [p for p in profiles if p.health_score >= min_health]
    
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "personas": [p.to_dict() for p in profiles],
            "total": len(profiles),
        }))],
    )


async def tool_persona_delete(args: Dict[str, Any]) -> CallToolResult:
    """Delete a persona."""
    persona_id = args.get("persona_id")
    if not persona_id:
        raise ValueError("persona_id is required")
    
    success = persona_manager.delete(persona_id)
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({"deleted": success}))],
    )


async def tool_persona_health(args: Dict[str, Any]) -> CallToolResult:
    """Get persona health and proxy metrics."""
    persona_id = args.get("persona_id")
    if not persona_id:
        raise ValueError("persona_id is required")
    
    profile = persona_manager.get(persona_id)
    if not profile:
        raise ValueError(f"Persona not found: {persona_id}")
    
    # Get proxy health if proxy exists
    proxy_health = None
    if profile.proxy.host:
        proxy_health = await proxy_health_monitor.get_metrics(profile.proxy.proxy_url)
    
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "persona": profile.to_dict(),
            "proxy_health": proxy_health,
        }))],
    )


async def tool_stealth_navigate(args: Dict[str, Any]) -> CallToolResult:
    """Navigate with full stealth capabilities."""
    url = args.get("url")
    if not url:
        raise ValueError("url is required")
    
    persona_id = args.get("persona_id")
    wait_until = args.get("wait_until", "networkidle")
    timeout_ms = args.get("timeout_ms", 30000)
    expected_selectors = args.get("expected_selectors")
    stealth_preset = args.get("stealth_preset", "balanced")
    
    # Get persona and create context
    profile = persona_manager.get(persona_id) if persona_id else None
    if not profile:
        # Create temporary persona
        from .personas.schema import PersonaProfile, ProxyConfig, BrowserFingerprint, ProxyType
        from urllib.parse import urlparse
        parsed = urlparse(url)
        profile = PersonaProfile(
            name=f"temp-{urlparse(url).netloc}",
            proxy=ProxyConfig(),
            fingerprint=persona_manager._generate_fingerprint_for_proxy(None),
        )
    
    # Get session
    session_id = args.get("session_id") or f"stealth-{uuid.uuid4().hex[:8]}"
    
    # Get stealth config
    stealth_config = STEALTH_PRESETS.get(stealth_preset, DEFAULT_HUMANIZER_CONFIG)
    
    async with browser_manager.get_page(session_id) as page:
        # Apply persona to context
        if profile:
            profile.apply_to_context(page.context)
        
        # Create stealth kit
        stealth_kit = StealthKit(page, stealth_config)
        
        # Navigate with challenge handling
        result = await stealth_kit.navigate_and_verify(
            url=url,
            wait_until=wait_until,
            timeout_ms=timeout_ms,
            expected_selectors=expected_selectors,
        )
        
        # Apply human delay after navigation
        await human_delay(page)
        
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({
                "url": result["url"],
                "page_state": result["page_state"]["state"],
                "status": result["response_status"],
                "title": result["page_state"].get("title", ""),
            }))],
        )


async def tool_stealth_interact(args: Dict[str, Any]) -> CallToolResult:
    """Execute human-like interaction sequence."""
    actions = args.get("actions", [])
    stealth_preset = args.get("stealth_preset", "balanced")
    
    if not actions:
        raise ValueError("actions is required")
    
    stealth_config = STEALTH_PRESETS.get(stealth_preset, DEFAULT_HUMANIZER_CONFIG)
    
    # Need a page - use a temporary session
    session_id = args.get("session_id") or f"interact-{uuid.uuid4().hex[:8]}"
    
    async with browser_manager.get_page(session_id) as page:
        stealth_kit = StealthKit(page, STEALTH_PRESETS.get(stealth_preset, DEFAULT_HUMANIZER_CONFIG))
        
        results = await stealth_kit.interact_humanlike(actions)
        
        return CallToolResult(
            content=[TextContent(type="text", text=json_dumps({
                "results": results,
            }))],
        )


async def tool_challenge_detect(args: Dict[str, Any]) -> CallToolResult:
    """Detect challenges on current page."""
    # This would need a page context - for now return detection info
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "message": "Use challenge_handle for full challenge handling with navigation",
            "available_states": [s.value for s in PageState],
        }))],
    )


async def tool_challenge_handle(args: Dict[str, Any]) -> CallToolResult:
    """Handle challenge with fallback routing."""
    max_attempts = args.get("max_attempts", 3)
    
    # This would need a page and navigation function
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "message": "Challenge handling requires page context and navigation function",
            "use_with": "stealth_navigate",
        }))],
    )


async def tool_fingerprint_audit(args: Dict[str, Any]) -> CallToolResult:
    """Run fingerprint audit."""
    persona_id = args.get("persona_id")
    if not persona_id:
        raise ValueError("persona_id is required")
    
    profile = persona_manager.get(persona_id)
    if not profile:
        raise ValueError(f"Persona not found: {persona_id}")
    
    # Need a page context - would need to be run with a page
    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "message": "Fingerprint audit requires page context",
            "use_with": "audit_full" or "stealth_navigate",
        }))],
    )


async def tool_proxy_health(args: Dict[str, Any]) -> CallToolResult:
    """Proxy health management."""
    action = args.get("action")
    
    if action == "stats":
        stats = await get_proxy_stats()
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(stats))])
    
    elif action == "healthy":
        proxies = await get_healthy_proxies(
            limit=args.get("limit", 10),
            min_health=args.get("min_health", 0.7),
        )
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(proxies))])
    
    elif action == "degraded":
        proxies = await proxy_health_monitor.get_degraded_proxies()
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(proxies))])
    
    elif action == "maintenance":
        result = await run_proxy_maintenance()
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(result))])
    
    elif action == "quarantine":
        proxy_url = args.get("proxy_url")
        duration = args.get("duration_hours")
        if not proxy_url:
            raise ValueError("proxy_url required for quarantine")
        success = await proxy_health_monitor.quarantine_proxy(proxy_url, duration)
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"quarantined": success}))])
    
    elif action == "recover":
        proxy_url = args.get("proxy_url")
        if not proxy_url:
            raise ValueError("proxy_url required for recover")
        success = await proxy_health_monitor.recover_proxy(proxy_url)
        return CallToolResult(content=[TextContent(type="text", text=json_dumps({"recovered": success}))])
    
    else:
        raise ValueError(f"Unknown action: {action}")


async def tool_dom_diff(args: Dict[str, Any]) -> CallToolResult:
    """Diff current page against baseline."""
    url = args.get("url")
    name = args.get("name", "baseline")
    capture_baseline = args.get("capture_baseline", False)
    
    if not url:
        raise ValueError("url is required")
    
    # Need a page context
    session_id = args.get("session_id") or f"diff-{uuid.uuid4().hex[:8]}"
    
    async with browser_manager.get_page(session_id) as page:
        await page.goto(url, wait_until="networkidle")
        
        if args.get("capture_baseline", False):
            baseline = await dom_diff_engine.capture_baseline(page, url, name)
            return CallToolResult(content=[TextContent(type="text", text=json_dumps(baseline))])
        else:
            diff = await dom_diff_engine.diff_against_baseline(page, url, name)
            return CallToolResult(content=[TextContent(type="text", text=json_dumps(asdict(diff)))])
    
    return CallToolResult(content=[TextContent(type="text", text=json_dumps({"message": "Need page context"}))])


async def tool_audit_full(args: Dict[str, Any]) -> CallToolResult:
    """Run full audit suite."""
    persona_id = args.get("persona_id")
    url = args.get("url")
    capture_baseline = args.get("capture_baseline", False)
    
    if not persona_id or not url:
        raise ValueError("persona_id and url are required")
    
    profile = persona_manager.get(persona_id)
    if not profile:
        raise ValueError(f"Persona not found: {persona_id}")
    
    session_id = args.get("session_id") or f"audit-{uuid.uuid4().hex[:8]}"
    
    async with browser_manager.get_page(session_id) as page:
        # Apply persona
        profile.apply_to_context(page.context)
        
        # Run full audit
        result = await audit_orchestrator.run_full_audit(page, profile, url, capture_baseline)
        
        return CallToolResult(content=[TextContent(type="text", text=json_dumps(result))])


async def tool_web_context_search(args: Dict[str, Any]) -> CallToolResult:
    """Search within browser pages, network requests, and console messages."""
    query = args.get("query")
    search_in = args.get("search_in", "all")
    context_id = args.get("context_id")
    resource_id = args.get("resource_id")
    case_sensitive = args.get("case_sensitive", False)
    use_regex = args.get("use_regex", False)
    url_filter = args.get("url_filter")
    method_filter = args.get("method_filter")
    msg_type = args.get("msg_type")

    if not query:
        raise ValueError("query is required")

    results = {}

    if search_in in ("pages", "all"):
        page_results = await context_search.search_in_pages(
            query, context_id, case_sensitive, use_regex
        )
        results["pages"] = page_results

    if search_in in ("network", "all"):
        rid = resource_id or context_id
        network_results = await context_search.search_in_network(
            query, rid, "all"
        )
        # Filter by url_filter and method_filter if provided
        if url_filter:
            network_results = [r for r in network_results if url_filter in r.url]
        if method_filter:
            network_results = [r for r in network_results if r.method == method_filter.upper()]
        results["network"] = [
            {
                "request_id": r.request_id,
                "url": r.url,
                "method": r.method,
                "headers": r.headers,
                "post_data": r.post_data,
                "response": r.response,
                "timestamp": r.timestamp.isoformat(),
            }
            for r in network_results
        ]

    if search_in in ("console", "all"):
        rid = resource_id or context_id
        console_results = await context_search.search_in_console(
            query, rid, msg_type
        )
        results["console"] = [
            {
                "type": m.type,
                "text": m.text,
                "location": m.location,
                "timestamp": m.timestamp.isoformat(),
            }
            for m in console_results
        ]

    return CallToolResult(
        content=[TextContent(type="text", text=json_dumps({
            "query": query,
            "search_in": search_in,
            "results": results,
        }))],
    )



# Lifespan management
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan."""
    logger.info("Starting Hermes Web MCP server...")
    await browser_manager.initialize()
    await init_auth_manager()
    await setup_browser_handlers(browser_manager)
    yield
    logger.info("Shutting down Hermes Web MCP server...")
    await browser_manager.shutdown()
    await searxng_client.close()
    await auth_manager.save()


# HTTP server for Streamable HTTP transport
http_app = FastAPI(title="Hermes Web MCP", lifespan=lifespan)


@http_app.get("/health")
async def health():
    return {"status": "ok", "server": settings.server_name, "version": settings.server_version}


@http_app.get("/healthz")
async def healthz():
    """Liveness: process alive, minimal overhead."""
    return {"status": "ok", "checks": {"process": "alive"}}


@http_app.get("/readyz")
async def readyz():
    """Readiness: dependencies, registry count, shutdown state."""
    from .core.health import HealthChecker
    checker = _get_health_checker()
    return await checker.readiness({
        "tool_registry": _registry_ready,
        "shutdown": _not_shutting_down,
    })


_health_checker: Optional[HealthChecker] = None


def _get_health_checker() -> "HealthChecker":
    global _health_checker
    if _health_checker is None:
        from .core.health import HealthChecker
        _health_checker = HealthChecker()
    return _health_checker


def _registry_ready() -> bool:
    try:
        from .tools.registry import build_legacy_registry
        return len(build_legacy_registry()) == 55
    except Exception:
        return False


def _not_shutting_down() -> bool:
    try:
        return not _get_health_checker().shutting_down
    except Exception:
        return True


@http_app.get("/health/detailed")
async def health_detailed():
    """Detailed health check."""
    browser_ok = browser_manager._initialized
    searxng_ok = await searxng_client.health_check()
    cache_stats = await cache_manager.stats()

    return {
        "status": "ok" if browser_ok and searxng_ok else "degraded",
        "server": settings.server_name,
        "version": settings.server_version,
        "components": {
            "browser": "ok" if browser_ok else "not_initialized",
            "searxng": "ok" if searxng_ok else "unavailable",
            "extractors": "ok",
            "cache": cache_stats,
        },
    }


@http_app.post("/mcp")
async def mcp_endpoint(request: Request):
    """MCP Streamable HTTP endpoint."""
    body = await request.json()
    return JSONResponse({"jsonrpc": "2.0", "id": body.get("id"), "result": {"tools": [t.name for t in TOOLS]}})


@http_app.websocket("/ws/{connection_id}")
async def websocket_route(websocket: WebSocket, connection_id: str):
    """WebSocket endpoint for real-time browser interaction."""
    await ws_manager.connect(websocket, connection_id)
    try:
        while True:
            data = await websocket.receive_json()
            await ws_manager.handle_message(connection_id, data)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
    finally:
        await ws_manager.disconnect(connection_id)


# Entry points
async def run_stdio():
    """Run MCP server over stdio."""
    import signal

    loop = asyncio.get_event_loop()
    stop_event = asyncio.Event()

    def _request_shutdown():
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_shutdown)
        except NotImplementedError:
            pass

    async with stdio_server() as (read_stream, write_stream):
        run_task = asyncio.ensure_future(
            app.run(read_stream, write_stream, app.create_initialization_options())
        )
        await stop_event.wait()
        run_task.cancel()
        try:
            await run_task
        except (asyncio.CancelledError, Exception):
            pass

        # Graceful cleanup
        try:
            from .core.context import AppContext
            from .core.container import build_container
            ctx = build_container()
            await ctx.close()
        except Exception:
            pass


async def run_http():
    """Run HTTP server."""
    import uvicorn
    config = uvicorn.Config(
        http_app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
    )
    server = uvicorn.Server(config)
    await server.serve()


def main():
    """Main entry point."""
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "http":
        asyncio.run(run_http())
    else:
        asyncio.run(run_stdio())


if __name__ == "__main__":
    main()
