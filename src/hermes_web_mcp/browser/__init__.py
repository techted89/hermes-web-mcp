"""Browser package."""

from .manager import browser_manager, BrowserSession, BrowserManager
from .actions import (
    BrowserAction,
    BrowserActionType,
    execute_browser_steps,
    list_page_elements,
    BrowserStepResult,
)
from .resources import (
    browser_resource_manager,
    context_search,
    BrowserResourceManager,
    ContextSearch,
    BrowserResource,
    NetworkRequest,
    ConsoleMessage,
    get_page_resources,
    capture_network_for_url,
    capture_console_for_url,
)

__all__ = [
    # Manager
    "browser_manager", "BrowserSession", "BrowserManager",
    # Actions
    "BrowserAction", "BrowserActionType",
    "execute_browser_steps", "list_page_elements", "BrowserStepResult",
    # Resources
    "browser_resource_manager", "context_search",
    "BrowserResourceManager", "ContextSearch",
    "BrowserResource", "NetworkRequest", "ConsoleMessage",
    "get_page_resources", "capture_network_for_url", "capture_console_for_url",
]
