"""Search package."""

from .searxng import searxng_client, SearchResponse, SearchResult
from .free_engines import (
    search_engine_manager,
    SearchEngineManager,
    DuckDuckGoHTML,
    BraveSearchAPI,
    GoogleCustomSearchAPI,
    BingWebSearchAPI,
    SerpAPI,
    init_default_engines,
)
from .automation import (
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
from .batch import (
    multi_provider_batch_search,
    research_workflow,
    MultiProviderBatchSearch,
    ResearchWorkflow,
    BatchSearchConfig,
    BatchSearchResult,
    SearchKeyword,
    KeywordExpander,
    batch_search_topic,
    batch_search_keywords,
    batch_compare,
)
from .engine_automation import (
    search_engine_automator,
    multi_agent_orchestrator,
    SearchEngineAutomator,
    MultiAgentSearchOrchestrator,
    SearchEngineScript,
    SearchEngineResult,
    CombinedSearchResult,
    QUICK_TEMPLATES,
    quick_search,
    research_workflow as engine_research_workflow,
)
from .specialized import (
    specialized_automator,
    specialized_orchestrator,
    SpecializedSearchAutomator,
    SpecializedSearchOrchestrator,
    SpecializedEngine,
    CATEGORY_TEMPLATES,
    quick_specialized_search,
    deep_dive_research,
)

__all__ = [
    # SearXNG
    "searxng_client", "SearchResponse", "SearchResult",
    # Free engines
    "search_engine_manager", "SearchEngineManager",
    "DuckDuckGoHTML", "BraveSearchAPI", "GoogleCustomSearchAPI",
    "BingWebSearchAPI", "SerpAPI", "init_default_engines",
    # Automation
    "search_automation", "api_search_automation",
    "SearchAutomation", "APISearchAutomation",
    "SearchWorkflowBuilder", "create_workflow",
    "SearchWorkflowStep", "SearchWorkflowResult",
    "SEARCH_ENGINES",
    # Batch search
    "multi_provider_batch_search", "research_workflow",
    "MultiProviderBatchSearch", "ResearchWorkflow",
    "BatchSearchConfig", "BatchSearchResult", "SearchKeyword",
    "KeywordExpander",
    "batch_search_topic", "batch_search_keywords", "batch_compare",
    # Engine automation
    "search_engine_automator", "multi_agent_orchestrator",
    "SearchEngineAutomator", "MultiAgentSearchOrchestrator",
    "SearchEngineScript", "SearchEngineResult", "CombinedSearchResult",
    "QUICK_TEMPLATES", "quick_search", "engine_research_workflow",
    # Specialized search
    "specialized_automator", "specialized_orchestrator",
    "SpecializedSearchAutomator", "SpecializedSearchOrchestrator",
    "SpecializedEngine", "CATEGORY_TEMPLATES",
    "quick_specialized_search", "deep_dive_research",
]
