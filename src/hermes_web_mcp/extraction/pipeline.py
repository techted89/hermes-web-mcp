"""Post-Render Extraction Pipeline: Crawl4AI / Trafilatura / Readability.

Clean HTML-to-Markdown extraction pipeline for agent-friendly content.
"""

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Union

import trafilatura
from bs4 import BeautifulSoup

# Optional imports
try:
    from crawl4ai import AsyncWebCrawler, CrawlerRunConfig, CacheMode
    from crawl4ai.content_filter_strategy import PruningContentFilter
    from crawl4ai.markdown_generator import DefaultMarkdownGenerator
    CRAWL4AI_AVAILABLE = True
except ImportError:
    CRAWL4AI_AVAILABLE = False

try:
    from readability import Document
    READABILITY_AVAILABLE = True
except ImportError:
    READABILITY_AVAILABLE = False

from playwright.async_api import Page

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class ExtractionConfig:
    """Configuration for extraction pipeline."""
    # Method selection
    method: str = "auto"  # auto, trafilatura, crawl4ai, readability, bs4
    
    # Output format
    output_format: str = "markdown"  # markdown, html, text, json
    
    # Content filtering
    include_links: bool = True
    include_images: bool = True
    include_tables: bool = True
    include_comments: bool = False
    include_formatting: bool = True
    
    # Content filters
    min_text_length: int = 50
    max_text_length: int = 100000
    
    # Pruning
    prune_threshold: float = 0.3  # Remove elements with text ratio below this
    remove_selectors: List[str] = field(default_factory=lambda: [
        "nav", "footer", "header", "aside", "script", "style",
        "noscript", "iframe", "svg", "canvas", "form",
        ".nav", ".navbar", ".footer", ".header", ".sidebar",
        ".ad", ".ads", ".advertisement", ".banner",
        ".cookie", ".consent", ".popup", ".modal",
        "[role='navigation']", "[role='banner']", "[role='contentinfo']",
    ])
    
    # Crawl4AI specific
    crawl4ai_config: Dict[str, Any] = field(default_factory=lambda: {
        "word_count_threshold": 10,
        "extraction_threshold": 0.3,
        "prune_threshold": 0.3,
    })


@dataclass
class ExtractionResult:
    """Result of content extraction."""
    url: str
    title: str
    markdown: str
    html: str
    text: str
    metadata: Dict[str, Any] = field(default_factory=dict)
    links: List[Dict[str, str]] = field(default_factory=list)
    images: List[Dict[str, str]] = field(default_factory=list)
    tables: List[Dict[str, Any]] = field(default_factory=list)
    metadata_extracted: Dict[str, Any] = field(default_factory=dict)
    method_used: str = ""
    extraction_time_ms: int = 0
    word_count: int = 0
    char_count: int = 0
    success: bool = True
    error: str = ""


class ExtractionPipeline:
    """Unified extraction pipeline with multiple backends."""
    
    def __init__(self, config: Optional[ExtractionConfig] = None):
        self.config = config or ExtractionConfig()
        self._crawl4ai_crawler = None
    
    async def initialize(self):
        """Initialize extraction backends."""
        if self.config.method in ("crawl4ai", "auto") and CRAWL4AI_AVAILABLE:
            try:
                self._crawl4ai_crawler = AsyncWebCrawler(
                    verbose=False,
                    headless=True,
                )
                await self._crawl4ai_crawler.__aenter__()
                logger.info("Crawl4AI crawler initialized")
            except Exception as e:
                logger.warning(f"Failed to initialize Crawl4AI: {e}")
                self._crawl4ai_crawler = None
    
    async def close(self):
        """Close resources."""
        if self._crawl4ai_crawler:
            await self._crawl4ai_crawler.__aexit__(None, None, None)
    
    async def extract(
        self,
        page: Page,
        config: Optional[ExtractionConfig] = None,
    ) -> ExtractionResult:
        """Extract content from a Playwright page."""
        config = config or self.config
        start_time = datetime.utcnow()
        
        # Get page content
        html = await page.content()
        url = page.url
        title = await page.title()
        
        # Try extraction methods in order of preference
        methods = self._get_method_order(config.method)
        
        last_error = None
        for method in methods:
            try:
                if method == "crawl4ai" and self._crawl4ai_crawler:
                    result = await self._extract_crawl4ai(page, html, url)
                elif method == "trafilatura":
                    result = self._extract_trafilatura(html, url, title)
                elif method == "readability" and READABILITY_AVAILABLE:
                    result = self._extract_readability(html, url)
                elif method == "bs4":
                    result = self._extract_bs4(html, url, title)
                else:
                    continue
                
                if result and result.success:
                    result.method_used = method
                    result.extraction_time_ms = int((datetime.utcnow() - start_time).total_seconds() * 1000)
                    return result
                else:
                    last_error = result.error if result else "Unknown error"
                    
            except Exception as e:
                logger.warning(f"Extraction method {method} failed: {e}")
                last_error = str(e)
        
        # All methods failed
        return ExtractionResult(
            url=url,
            title="",
            markdown="",
            html=html,
            text="",
            method_used="none",
            extraction_time_ms=int((datetime.utcnow() - start_time).total_seconds() * 1000),
            success=False,
            error=last_error or "All extraction methods failed",
        )
    
    def _get_method_order(self, method: str) -> List[str]:
        """Determine extraction method order."""
        if method == "auto":
            # Prefer order: crawl4ai > trafilatura > readability > bs4
            order = []
            if CRAWL4AI_AVAILABLE:
                order.append("crawl4ai")
            order.append("trafilatura")
            if READABILITY_AVAILABLE:
                order.append("readability")
            order.append("bs4")
            return order
        return [method]
    
    async def _extract_crawl4ai(self, page: Page, html: str, url: str) -> ExtractionResult:
        """Extract using Crawl4AI."""
        try:
            config = CrawlerRunConfig(
                cache_mode=CacheMode.BYPASS,
                word_count_threshold=self.config.crawl4ai_config.get("word_count_threshold", 10),
                extraction_threshold=self.config.crawl4ai_config.get("extraction_threshold", 0.3),
                css_selector="body",
                excluded_tags=self.config.remove_selectors,
                keep_data_attributes=False,
                remove_overlay_elements=True,
                process_iframes=False,
                remove_forms=True,
                markdown_generator=DefaultMarkdownGenerator(
                    content_filter=PruningContentFilter(
                        threshold=self.config.crawl4ai_config.get("prune_threshold", 0.3),
                        threshold_type="ratio",
                        min_word_threshold=10,
                    ),
                    options={
                        "include_links": self.config.include_links,
                        "include_images": self.config.include_images,
                        "include_tables": self.config.include_tables,
                    },
                ),
            )
            
            result = await self._crawl4ai_crawler.arun(
                url=url,
                html=html,
                config=config,
            )
            
            if not result.success:
                return ExtractionResult(
                    url=url,
                    title="",
                    markdown="",
                    html="",
                    text="",
                    success=False,
                    error=result.error_message or "Crawl4AI extraction failed",
                )
            
            # Extract links and images
            soup = BeautifulSoup(html, "html.parser")
            links = [
                {"text": a.get_text(strip=True), "href": a.get("href", "")}
                for a in soup.find_all("a", href=True)
            ]
            images = [
                {"alt": img.get("alt", ""), "src": img.get("src", "")}
                for img in soup.find_all("img", src=True)
            ]
            
            return ExtractionResult(
                url=url,
                title=result.metadata.get("title", ""),
                markdown=result.markdown or "",
                html=html,
                text=result.markdown or "",
                metadata=result.metadata,
                links=links,
                images=images,
                success=True,
            )
            
        except Exception as e:
            logger.error(f"Crawl4AI extraction failed: {e}")
            return ExtractionResult(
                url=url,
                title="",
                markdown="",
                html=html,
                text="",
                success=False,
                error=str(e),
            )
    
    def _extract_trafilatura(self, html: str, url: str, title: str = "") -> ExtractionResult:
        """Extract using Trafilatura."""
        try:
            # Extract markdown
            markdown = trafilatura.extract(
                html,
                output_format="markdown",
                include_links=self.config.include_links,
                include_images=self.config.include_images,
                include_tables=self.config.include_tables,
                include_comments=self.config.include_comments,
                include_formatting=self.config.include_formatting,
                no_fallback=False,
                url=url,
            )
            
            if not markdown:
                return ExtractionResult(
                    url=url,
                    title=title,
                    markdown="",
                    html=html,
                    text="",
                    success=False,
                    error="Trafilatura returned empty content",
                )
            
            # Extract metadata
            metadata = trafilatura.extract_metadata(html)
            
            # Extract links and images
            soup = BeautifulSoup(html, "html.parser")
            links = [
                {"text": a.get_text(strip=True), "href": a.get("href", "")}
                for a in soup.find_all("a", href=True)
            ]
            images = [
                {"alt": img.get("alt", ""), "src": img.get("src", "")}
                for img in soup.find_all("img", src=True)
            ]
            
            # Extract tables
            tables = []
            for table in soup.find_all("table"):
                rows = []
                for row in table.find_all("tr"):
                    cells = [cell.get_text(strip=True) for row in row.find_all(["td", "th"])]
                    if cells:
                        rows.append(cells)
                if rows:
                    tables.append({"rows": rows})
            
            # Get text content
            text = soup.get_text(separator="\n", strip=True)
            
            meta = {}
            if metadata:
                meta = {
                    "title": metadata.title,
                    "author": metadata.author,
                    "date": metadata.date,
                    "description": metadata.description,
                    "categories": metadata.categories,
                    "tags": metadata.tags,
                    "license": metadata.license,
                    "hostname": metadata.hostname,
                }
            
            return ExtractionResult(
                url=url,
                title=metadata.title if metadata else title,
                markdown=markdown,
                html=html,
                text=text,
                metadata=meta,
                links=links[:100],  # Limit links
                images=images[:50],  # Limit images
                tables=tables[:20],  # Limit tables
                success=True,
            )
            
        except Exception as e:
            logger.error(f"Trafilatura extraction failed: {e}")
            return ExtractionResult(
                url=url,
                title=title,
                markdown="",
                html=html,
                text="",
                success=False,
                error=str(e),
            )
    
    def _extract_readability(self, html: str, url: str) -> ExtractionResult:
        """Extract using Mozilla Readability."""
        try:
            doc = Document(html)
            title = doc.title()
            content_html = doc.summary()
            
            # Convert to markdown
            soup = BeautifulSoup(content_html, "html.parser")
            markdown = self._html_to_markdown(soup)
            
            # Get text
            text = soup.get_text(separator="\n", strip=True)
            
            # Extract links and images
            soup_full = BeautifulSoup(html, "html.parser")
            links = [
                {"text": a.get_text(strip=True), "href": a.get("href", "")}
                for a in soup_full.find_all("a", href=True)
            ]
            images = [
                {"alt": img.get("alt", ""), "src": img.get("src", "")}
                for img in soup_full.find_all("img", src=True)
            ]
            
            return ExtractionResult(
                url=url,
                title=title,
                markdown=markdown,
                html=content_html,
                text=text,
                metadata={"title": title},
                links=links[:100],
                images=images[:50],
                success=True,
            )
        except Exception as e:
            logger.error(f"Readability extraction failed: {e}")
            return ExtractionResult(
                url=url,
                title="",
                markdown="",
                html=html,
                text="",
                success=False,
                error=str(e),
            )
    
    def _extract_bs4(self, html: str, url: str, title: str = "") -> ExtractionResult:
        """Extract using BeautifulSoup with pruning."""
        try:
            soup = BeautifulSoup(html, "html.parser")
            
            # Remove unwanted elements
            for selector in self.config.remove_selectors:
                for elem in soup.select(selector):
                    elem.decompose()
            
            # Remove elements with low text-to-HTML ratio
            self._prune_low_content(soup)
            
            # Get main content
            main = soup.find("main") or soup.find("article") or soup.find("body")
            if main:
                content_soup = main
            else:
                content_soup = soup
            
            # Convert to markdown
            markdown = self._html_to_markdown(content_soup)
            text = content_soup.get_text(separator="\n", strip=True)
            
            # Extract links and images
            links = [
                {"text": a.get_text(strip=True), "href": a.get("href", "")}
                for a in soup.find_all("a", href=True)
            ]
            images = [
                {"alt": img.get("alt", ""), "src": img.get("src", "")}
                for img in soup.find_all("img", src=True)
            ]
            
            return ExtractionResult(
                url=url,
                title=title,
                markdown=markdown,
                html=str(content_soup),
                text=text,
                metadata={},
                links=links[:100],
                images=images[:50],
                success=True,
            )
        except Exception as e:
            logger.error(f"BS4 extraction failed: {e}")
            return ExtractionResult(
                url=url,
                title=title,
                markdown="",
                html=html,
                text="",
                success=False,
                error=str(e),
            )
    
    def _prune_low_content(self, soup: BeautifulSoup) -> None:
        """Remove elements with low text-to-HTML ratio."""
        threshold = self.config.prune_threshold
        
        for elem in soup.find_all(True):
            if elem.name in ["script", "style", "nav", "footer", "header", "aside"]:
                elem.decompose()
                continue
            
            html_len = len(str(elem))
            text_len = len(elem.get_text(strip=True))
            
            if html_len > 0 and text_len / html_len < threshold:
                # Check if it's a content container we should keep
                if elem.name not in ["p", "div", "section", "article", "span", "li", "td", "th"]:
                    elem.decompose()
    
    def _html_to_markdown(self, soup: BeautifulSoup) -> str:
        """Convert BeautifulSoup to markdown."""
        markdown_parts = []
        
        for elem in soup.descendants:
            if elem.name is None:
                # Text node
                text = elem.strip()
                if text:
                    markdown_parts.append(text)
            elif elem.name in ["h1", "h2", "h3", "h4", "h5", "h6"]:
                level = int(elem.name[1])
                markdown_parts.append(f"\n{'#' * level} {elem.get_text(strip=True)}\n")
            elif elem.name == "p":
                text = elem.get_text(strip=True)
                if text:
                    markdown_parts.append(f"\n{text}\n")
            elif elem.name in ["ul", "ol"]:
                for li in elem.find_all("li", recursive=False):
                    markdown_parts.append(f"- {li.get_text(strip=True)}")
                markdown_parts.append("")
            elif elem.name == "a" and elem.get("href"):
                text = elem.get_text(strip=True)
                href = elem.get("href", "")
                if text and href:
                    markdown_parts.append(f"[{text}]({href})")
            elif elem.name == "img" and elem.get("src"):
                alt = elem.get("alt", "")
                src = elem.get("src", "")
                markdown_parts.append(f"![{alt}]({src})")
            elif elem.name == "table":
                markdown_parts.append(self._table_to_markdown(elem))
                markdown_parts.append("")
        
        return "\n".join(markdown_parts)
    
    def _table_to_markdown(self, table: BeautifulSoup) -> str:
        """Convert HTML table to markdown."""
        rows = []
        for row in table.find_all("tr"):
            cells = []
            for cell in row.find_all(["td", "th"]):
                cells.append(cell.get_text(strip=True).replace("|", "\\|"))
            if cells:
                rows.append("| " + " | ".join(cells) + " |")
        
        if not rows:
            return ""
        
        # Add header separator
        if len(rows) > 1:
            header_sep = "| " + " | ".join(["---"] * len(rows[0].split("|")[1:-1])) + " |"
            rows.insert(1, header_sep)
        
        return "\n".join(rows)


# ==================== Specialized Extractors ====================

class StructuredExtractor:
    """Extract structured data from pages using CSS selectors."""
    
    def __init__(self, page: Page):
        self.page = page
    
    async def extract_list(
        self,
        item_selector: str,
        field_selectors: Dict[str, str],
        limit: int = 100,
    ) -> List[Dict[str, str]]:
        """Extract list of items with specified fields."""
        items = await self.page.query_selector_all(item_selector)
        results = []
        
        for i, item in enumerate(items[:limit]):
            data = {}
            for field_name, selector in field_selectors.items():
                try:
                    elem = await item.query_selector(selector)
                    if elem:
                        # Try different extraction methods
                        if await elem.evaluate("el => el.tagName.toLowerCase()") == "a":
                            data[field_name] = await elem.get_attribute("href") or await elem.inner_text()
                        elif await elem.evaluate("el => el.tagName.toLowerCase()") == "img":
                            data[field_name] = await elem.get_attribute("src") or await elem.get_attribute("alt")
                        else:
                            data[field_name] = await elem.inner_text()
                    else:
                        data[field_name] = ""
                except Exception:
                    data[field_name] = ""
            results.append(data)
        
        return results
    
    async def extract_table(
        self,
        table_selector: str,
        header_selector: str = "th",
        row_selector: str = "tr",
        cell_selector: str = "td, th",
    ) -> List[Dict[str, str]]:
        """Extract HTML table as list of dicts."""
        table = await self.page.query_selector(table_selector)
        if not table:
            return []
        
        # Get headers
        header_row = await table.query_selector("thead tr") or await table.query_selector("tr")
        if not header_row:
            return []
        
        headers = []
        header_cells = await header_row.query_selector_all("th")
        for cell in header_cells:
            headers.append(await cell.inner_text())
        
        if not headers:
            # Use first row as headers
            first_row = await table.query_selector("tbody tr") or await table.query_selector("tr")
            if first_row:
                cells = await first_row.query_selector_all("td, th")
                for cell in cells:
                    headers.append(await cell.inner_text())
        
        # Get data rows
        rows = await table.query_selector_all("tbody tr")
        if not rows:
            rows = await table.query_selector_all("tr")[1:]  # Skip header
        
        results = []
        for row in rows:
            cells = await row.query_selector_all("td")
            if len(cells) == len(headers):
                row_data = {}
                for i, cell in enumerate(cells):
                    row_data[headers[i]] = await cell.inner_text()
                results.append(row_data)
        
        return results


# ==================== High-Level Extraction Functions ====================

async def extract_markdown(
    page: Page,
    selector: Optional[str] = None,
    config: Optional[ExtractionConfig] = None,
) -> str:
    """Extract page as clean Markdown."""
    pipeline = ExtractionPipeline(config)
    try:
        await pipeline.initialize()
        if selector:
            html = await page.locator(selector).inner_html()
            url = page.url
        else:
            html = await page.content()
            url = page.url
        
        result = await pipeline.extract(Page, config)  # Would need adaptation
        return result.markdown
    finally:
        await pipeline.close()


async def extract_structured(
    page: Page,
    schema: Dict[str, str],  # field_name -> selector
    item_selector: Optional[str] = None,
    limit: int = 100,
) -> List[Dict[str, str]]:
    """Extract structured data using CSS selectors."""
    extractor = StructuredExtractor(page)
    return await extractor.extract_list(item_selector or "*", schema, limit)


async def extract_table(
    page: Page,
    table_selector: str,
) -> List[Dict[str, str]]:
    """Extract HTML table as structured data."""
    extractor = StructuredExtractor(page)
    return await extractor.extract_table(table_selector)


# Global extraction pipeline
extraction_pipeline = ExtractionPipeline()


async def extract_clean_markdown(
    page: Page,
    selector: Optional[str] = None,
    config: Optional[ExtractionConfig] = None,
) -> str:
    """Quick markdown extraction."""
    pipeline = ExtractionPipeline(config)
    try:
        await pipeline.initialize()
        if selector:
            html = await page.locator(selector).inner_html()
        else:
            html = await page.content()
        
        # Use trafilatura directly for quick extraction
        markdown = trafilatura.extract(
            html,
            output_format="markdown",
            include_links=True,
            include_images=True,
            include_tables=True,
        )
        return markdown or ""
    finally:
        await pipeline.close()


async def extract_clean_text(
    page: Page,
    selector: Optional[str] = None,
) -> str:
    """Extract clean text content."""
    if selector:
        return await page.locator(selector).inner_text()
    return await page.evaluate("() => document.body.innerText")
