"""Browser interaction tools for the MCP server."""

import asyncio
import base64
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Union
from enum import Enum

from playwright.async_api import Page, Locator, TimeoutError as PlaywrightTimeoutError

from ..browser.manager import browser_manager
from ..config import settings

logger = logging.getLogger(__name__)


class BrowserActionType(str, Enum):
    """Types of browser actions."""
    CLICK = "click"
    TYPE = "type"
    SELECT = "select"
    HOVER = "hover"
    SCROLL = "scroll"
    WAIT = "wait"
    WAIT_FOR_SELECTOR = "wait_for_selector"
    WAIT_FOR_NAVIGATION = "wait_for_navigation"
    WAIT_FOR_TEXT = "wait_for_text"
    PRESS_KEY = "press_key"
    EVALUATE = "evaluate"
    SCREENSHOT = "screenshot"
    GO_BACK = "go_back"
    GO_FORWARD = "go_forward"
    REFRESH = "refresh"
    CLEAR = "clear"
    CHECK = "check"
    UNCHECK = "uncheck"
    FOCUS = "focus"
    DRAG_AND_DROP = "drag_and_drop"


@dataclass
class BrowserAction:
    """A single browser action."""
    action: BrowserActionType
    selector: Optional[str] = None
    selector_type: str = "css"  # css, xpath, text
    value: Optional[str] = None
    timeout_ms: Optional[int] = None
    options: Dict[str, Any] = None

    def __post_init__(self):
        if self.options is None:
            self.options = {}


@dataclass
class BrowserStepResult:
    """Result of executing a browser step."""
    success: bool
    action: BrowserAction
    error: Optional[str] = None
    data: Optional[Any] = None
    duration_ms: float = 0


async def execute_browser_steps(
    page: Page,
    steps: List[BrowserAction],
    stop_on_error: bool = True,
) -> List[BrowserStepResult]:
    """Execute a sequence of browser actions on a page."""
    results = []

    for step in steps:
        start_time = time.perf_counter()
        result = await execute_single_step(page, step)
        result.duration_ms = (time.perf_counter() - start_time) * 1000
        results.append(result)

        if not result.success and stop_on_error:
            logger.warning(f"Step failed, stopping: {step.action} - {result.error}")
            break

    return results


async def execute_single_step(page: Page, step: BrowserAction) -> BrowserStepResult:
    """Execute a single browser action."""
    try:
        if step.action == BrowserActionType.CLICK:
            await click_element(page, step)
        elif step.action == BrowserActionType.TYPE:
            await type_text(page, step)
        elif step.action == BrowserActionType.SELECT:
            await select_option(page, step)
        elif step.action == BrowserActionType.HOVER:
            await hover_element(page, step)
        elif step.action == BrowserActionType.SCROLL:
            await scroll_page(page, step)
        elif step.action == BrowserActionType.WAIT:
            await wait_time(step)
        elif step.action == BrowserActionType.WAIT_FOR_SELECTOR:
            await wait_for_selector(page, step)
        elif step.action == BrowserActionType.WAIT_FOR_NAVIGATION:
            await wait_for_navigation(page, step)
        elif step.action == BrowserActionType.WAIT_FOR_TEXT:
            await wait_for_text(page, step)
        elif step.action == BrowserActionType.PRESS_KEY:
            await press_key(page, step)
        elif step.action == BrowserActionType.EVALUATE:
            return await evaluate_script(page, step)
        elif step.action == BrowserActionType.SCREENSHOT:
            return await take_screenshot(page, step)
        elif step.action == BrowserActionType.GO_BACK:
            await page.go_back()
        elif step.action == BrowserActionType.GO_FORWARD:
            await page.go_forward()
        elif step.action == BrowserActionType.REFRESH:
            await page.reload()
        elif step.action == BrowserActionType.CLEAR:
            await clear_input(page, step)
        elif step.action == BrowserActionType.CHECK:
            await check_input(page, step)
        elif step.action == BrowserActionType.UNCHECK:
            await uncheck_input(page, step)
        elif step.action == BrowserActionType.FOCUS:
            await focus_element(page, step)
        elif step.action == BrowserActionType.DRAG_AND_DROP:
            await drag_and_drop(page, step)
        else:
            return BrowserStepResult(
                success=False,
                action=step,
                error=f"Unknown action: {step.action}",
            )

        return BrowserStepResult(success=True, action=step)

    except Exception as e:
        logger.error(f"Error executing step {step.action}: {e}")
        return BrowserStepResult(
            success=False,
            action=step,
            error=str(e),
        )


def get_locator(page: Page, step: BrowserAction) -> Locator:
    """Get a locator based on selector type."""
    if step.selector_type == "xpath":
        return page.locator(f"xpath={step.selector}")
    elif step.selector_type == "text":
        return page.get_by_text(step.selector, exact=False).first
    else:  # css
        return page.locator(step.selector)


async def click_element(page: Page, step: BrowserAction) -> None:
    """Click an element."""
    locator = get_locator(page, step)
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await locator.click(timeout=timeout)


async def type_text(page: Page, step: BrowserAction) -> None:
    """Type text into an element."""
    locator = get_locator(page, step)
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await locator.fill(step.value or "", timeout=timeout)


async def select_option(page: Page, step: BrowserAction) -> None:
    """Select an option from a dropdown."""
    locator = get_locator(page, step)
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await locator.select_option(step.value, timeout=timeout)


async def hover_element(page: Page, step: BrowserAction) -> None:
    """Hover over an element."""
    locator = get_locator(page, step)
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await locator.hover(timeout=timeout)


async def scroll_page(page: Page, step: BrowserAction) -> None:
    """Scroll the page."""
    value = step.value or "bottom"
    if value == "bottom":
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    elif value == "top":
        await page.evaluate("window.scrollTo(0, 0)")
    else:
        try:
            pixels = int(value)
            await page.evaluate(f"window.scrollBy(0, {pixels})")
        except ValueError:
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")


async def wait_time(step: BrowserAction) -> None:
    """Wait for a specified time."""
    ms = step.timeout_ms or 1000
    await asyncio.sleep(ms / 1000)


async def wait_for_selector(page: Page, step: BrowserAction) -> None:
    """Wait for an element to appear."""
    locator = get_locator(page, step)
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await locator.wait_for(state="visible", timeout=timeout)


async def wait_for_navigation(page: Page, step: BrowserAction) -> None:
    """Wait for navigation to complete."""
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await page.wait_for_load_state("networkidle", timeout=timeout)


async def wait_for_text(page: Page, step: BrowserAction) -> None:
    """Wait for text to appear on page."""
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await page.wait_for_function(
        f"document.body.innerText.includes('{step.value}')",
        timeout=timeout,
    )


async def press_key(page: Page, step: BrowserAction) -> None:
    """Press a keyboard key."""
    key = step.value or "Enter"
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await page.keyboard.press(key, timeout=timeout)


async def evaluate_script(page: Page, step: BrowserAction) -> BrowserStepResult:
    """Evaluate JavaScript on the page."""
    script = step.value or "() => {}"
    try:
        result = await page.evaluate(script)
        return BrowserStepResult(
            success=True,
            action=step,
            data=result,
        )
    except Exception as e:
        return BrowserStepResult(
            success=False,
            action=step,
            error=str(e),
        )


async def take_screenshot(page: Page, step: BrowserAction) -> BrowserStepResult:
    """Take a screenshot."""
    try:
        full_page = step.options.get("full_page", False)
        screenshot_bytes = await page.screenshot(full_page=full_page)
        encoded = base64.b64encode(screenshot_bytes).decode("utf-8")
        return BrowserStepResult(
            success=True,
            action=step,
            data={
                "format": "png",
                "data": encoded,
                "size": len(screenshot_bytes),
            },
        )
    except Exception as e:
        return BrowserStepResult(
            success=False,
            action=step,
            error=str(e),
        )


async def clear_input(page: Page, step: BrowserAction) -> None:
    """Clear an input field."""
    locator = get_locator(page, step)
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await locator.clear(timeout=timeout)


async def check_input(page: Page, step: BrowserAction) -> None:
    """Check a checkbox/radio."""
    locator = get_locator(page, step)
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await locator.check(timeout=timeout)


async def uncheck_input(page: Page, step: BrowserAction) -> None:
    """Uncheck a checkbox."""
    locator = get_locator(page, step)
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await locator.uncheck(timeout=timeout)


async def focus_element(page: Page, step: BrowserAction) -> None:
    """Focus an element."""
    locator = get_locator(page, step)
    timeout = step.timeout_ms or settings.browser_timeout_ms
    await locator.focus(timeout=timeout)


async def drag_and_drop(page: Page, step: BrowserAction) -> None:
    """Drag and drop between elements."""
    source_selector = step.selector
    target_selector = step.options.get("target")
    if not source_selector or not target_selector:
        raise ValueError("drag_and_drop requires both selector and target option")

    source = get_locator(page, BrowserAction(action=BrowserActionType.CLICK, selector=source_selector, selector_type=step.selector_type))
    target = get_locator(page, BrowserAction(action=BrowserActionType.CLICK, selector=target_selector, selector_type=step.selector_type))

    await source.drag_to(target)


async def list_page_elements(page: Page) -> List[Dict[str, Any]]:
    """List notable elements on the page with selectors."""
    elements = await page.evaluate("""
        () => {
            const elements = [];
            const selectors = 'a, button, input, select, textarea, [role="button"], [onclick], [href]';
            const nodes = document.querySelectorAll(selectors);
            
            nodes.forEach((el, idx) => {
                const rect = el.getBoundingClientRect();
                if (rect.width === 0 && rect.height === 0) return;
                
                elements.push({
                    index: idx,
                    tag: el.tagName.toLowerCase(),
                    selector: el.id ? '#' + el.id : 
                              el.className ? '.' + el.className.split(' ')[0] : 
                              el.tagName.toLowerCase() + ':nth-of-type(' + 
                              (Array.from(el.parentNode.children).indexOf(el) + 1) + ')',
                    text: el.innerText?.trim().slice(0, 200) || '',
                    type: el.type || '',
                    name: el.name || '',
                    id: el.id || '',
                    placeholder: el.placeholder || '',
                    ariaLabel: el.getAttribute('aria-label') || '',
                    href: el.href || '',
                    value: el.value || '',
                    isVisible: rect.width > 0 && rect.height > 0,
                    boundingBox: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
                });
            });
            
            return elements.slice(0, 100);
        }
    """)
    return elements