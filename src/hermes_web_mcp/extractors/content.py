"""Content extraction utilities with multiple extraction strategies."""

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Union
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from markdownify import markdownify as md
from readability import Document
import trafilatura
from playwright.async_api import Page

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class ExtractedContent:
    """Container for extracted content."""
    url: str
    title: str
    content: str
    markdown: str
    html: str
    metadata: Dict[str, Any]
    links: List[Dict[str, str]]
    images: List[Dict[str, str]]
    tables: List[Dict[str, Any]]
    extraction_method: str
    success: bool
    error: Optional[str] = None


class ContentExtractor:
    """Multi-strategy content extractor."""

    def __init__(self):
        self.timeout = settings.extract_timeout_ms / 1000

    async def extract_from_page(
        self,
        page: Page,
        url: str,
        method: str = "auto",
        extract_selectors: Optional[Dict[str, str]] = None,
        wait_for: Optional[str] = None,
    ) -> ExtractedContent:
        """Extract content from a Playwright page."""
        try:
            # Wait for optional selector
            if wait_for:
                await page.wait_for_selector(wait_for, timeout=settings.extract_timeout_ms)

            # Get page content
            html = await page.content()
            page_url = page.url

            return self.extract_from_html(html, page_url, method, extract_selectors)

        except Exception as e:
            logger.error(f"Extraction from page failed: {e}")
            return ExtractedContent(
                url=url,
                title="",
                content="",
                markdown="",
                html="",
                metadata={},
                links=[],
                images=[],
                tables=[],
                extraction_method=method,
                success=False,
                error=str(e),
            )

    def extract_from_html(
        self,
        html: str,
        url: str,
        method: str = "auto",
        extract_selectors: Optional[Dict[str, str]] = None,
    ) -> ExtractedContent:
        """Extract content from HTML using specified method."""
        methods = {
            "auto": self._auto_extract,
            "trafilatura": self._extract_trafilatura,
            "readability": self._extract_readability,
            "markdownify": self._extract_markdownify,
            "custom": lambda h, u: self._extract_custom(h, u, extract_selectors),
        }

        extractor = methods.get(method, self._auto_extract)
        return extractor(html, url)

    def _auto_extract(self, html: str, url: str) -> ExtractedContent:
        """Automatically choose best extraction method."""
        # Try trafilatura first (best for articles)
        result = self._extract_trafilatura(html, url)
        if result.success and len(result.content) > 500:
            return result

        # Fall back to readability
        result = self._extract_readability(html, url)
        if result.success and len(result.content) > 500:
            return result

        # Fall back to markdownify
        return self._extract_markdownify(html, url)

    def _extract_trafilatura(self, html: str, url: str) -> ExtractedContent:
        """Extract using trafilatura."""
        try:
            # Extract main content
            content = trafilatura.extract(
                html,
                include_comments=False,
                include_tables=True,
                no_fallback=False,
                url=url,
            )

            # Extract metadata
            metadata = trafilatura.extract_metadata(html)
            meta_dict = {}
            if metadata:
                meta_dict = {
                    "title": metadata.title,
                    "author": metadata.author,
                    "date": metadata.date,
                    "description": metadata.description,
                    "categories": metadata.categories,
                    "tags": metadata.tags,
                    "license": metadata.license,
                    "hostname": metadata.hostname,
                    "url": metadata.url,
                }

            # Get markdown version
            markdown = trafilatura.extract(
                html,
                output_format="markdown",
                include_links=True,
                include_images=True,
                include_tables=True,
            ) or ""

            # Extract links and images
            soup = BeautifulSoup(html, "lxml")
            links = self._extract_links(soup, url)
            images = self._extract_images(soup, url)
            tables = self._extract_tables(soup)

            title = meta_dict.get("title") or self._extract_title(soup)

            return ExtractedContent(
                url=url,
                title=title or "",
                content=content or "",
                markdown=markdown,
                html=html,
                metadata=meta_dict,
                links=links,
                images=images,
                tables=tables,
                extraction_method="trafilatura",
                success=bool(content),
            )
        except Exception as e:
            logger.warning(f"Trafilatura extraction failed: {e}")
            return ExtractedContent(
                url=url,
                title="",
                content="",
                markdown="",
                html=html,
                metadata={},
                links=[],
                images=[],
                tables=[],
                extraction_method="trafilatura",
                success=False,
                error=str(e),
            )

    def _extract_readability(self, html: str, url: str) -> ExtractedContent:
        """Extract using readability-lxml."""
        try:
            doc = Document(html)
            title = doc.title()
            content_html = doc.summary()

            # Convert to markdown
            markdown = md(content_html, heading_style="ATX")

            # Extract links and images from cleaned content
            soup = BeautifulSoup(content_html, "lxml")
            links = self._extract_links(soup, url)
            images = self._extract_images(soup, url)
            tables = self._extract_tables(soup)

            # Also get metadata from original
            orig_soup = BeautifulSoup(html, "lxml")
            meta_dict = self._extract_metadata(orig_soup)

            return ExtractedContent(
                url=url,
                title=title,
                content=soup.get_text(separator="\n", strip=True),
                markdown=markdown,
                html=content_html,
                metadata=meta_dict,
                links=links,
                images=images,
                tables=tables,
                extraction_method="readability",
                success=bool(content_html),
            )
        except Exception as e:
            logger.warning(f"Readability extraction failed: {e}")
            return ExtractedContent(
                url=url,
                title="",
                content="",
                markdown="",
                html=html,
                metadata={},
                links=[],
                images=[],
                tables=[],
                extraction_method="readability",
                success=False,
                error=str(e),
            )

    def _extract_markdownify(self, html: str, url: str) -> ExtractedContent:
        """Extract using markdownify."""
        try:
            soup = BeautifulSoup(html, "lxml")

            # Remove script/style/nav/footer
            for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript"]):
                tag.decompose()

            # Get main content area
            main = soup.find("main") or soup.find("article") or soup.find(role="main") or soup.body
            content_html = str(main) if main else html

            markdown = md(content_html, heading_style="ATX")
            content_text = soup.get_text(separator="\n", strip=True)

            title = self._extract_title(soup)
            links = self._extract_links(soup, url)
            images = self._extract_images(soup, url)
            tables = self._extract_tables(soup)
            meta_dict = self._extract_metadata(soup)

            return ExtractedContent(
                url=url,
                title=title,
                content=content_text,
                markdown=markdown,
                html=content_html,
                metadata=meta_dict,
                links=links,
                images=images,
                tables=tables,
                extraction_method="markdownify",
                success=bool(content_text),
            )
        except Exception as e:
            logger.warning(f"Markdownify extraction failed: {e}")
            return ExtractedContent(
                url=url,
                title="",
                content="",
                markdown="",
                html=html,
                metadata={},
                links=[],
                images=[],
                tables=[],
                extraction_method="markdownify",
                success=False,
                error=str(e),
            )

    def _extract_custom(
        self,
        html: str,
        url: str,
        selectors: Optional[Dict[str, str]],
    ) -> ExtractedContent:
        """Extract using custom CSS/XPath selectors."""
        try:
            soup = BeautifulSoup(html, "lxml")
            result = {}

            if selectors:
                for key, selector in selectors.items():
                    if selector.startswith("xpath:"):
                        # XPath not directly supported by BS4, use lxml
                        from lxml import etree
                        dom = etree.HTML(html)
                        elements = dom.xpath(selector[6:])
                        result[key] = [el.text_content().strip() for el in elements if el.text]
                    else:
                        elements = soup.select(selector)
                        if selector.endswith("[]"):
                            result[key] = [el.get_text(strip=True) for el in elements]
                        else:
                            result[key] = elements[0].get_text(strip=True) if elements else ""

            markdown = md(str(soup), heading_style="ATX")
            content_text = soup.get_text(separator="\n", strip=True)

            return ExtractedContent(
                url=url,
                title=self._extract_title(soup),
                content=content_text,
                markdown=markdown,
                html=html,
                metadata={"custom_extraction": result},
                links=self._extract_links(soup, url),
                images=self._extract_images(soup, url),
                tables=self._extract_tables(soup),
                extraction_method="custom",
                success=bool(result),
            )
        except Exception as e:
            logger.warning(f"Custom extraction failed: {e}")
            return ExtractedContent(
                url=url,
                title="",
                content="",
                markdown="",
                html=html,
                metadata={},
                links=[],
                images=[],
                tables=[],
                extraction_method="custom",
                success=False,
                error=str(e),
            )

    def _extract_title(self, soup: BeautifulSoup) -> str:
        """Extract page title."""
        # Try various title sources
        for selector in ["title", "h1", "meta[property='og:title']", "meta[name='twitter:title']"]:
            if selector.startswith("meta"):
                el = soup.select_one(selector)
                if el and el.get("content"):
                    return el["content"].strip()
            else:
                el = soup.select_one(selector)
                if el and el.get_text(strip=True):
                    return el.get_text(strip=True)
        return ""

    def _extract_metadata(self, soup: BeautifulSoup) -> Dict[str, Any]:
        """Extract metadata from page."""
        metadata = {}

        # Open Graph
        for meta in soup.find_all("meta", property=re.compile(r"^og:")):
            key = meta.get("property", "").replace("og:", "")
            if key and meta.get("content"):
                metadata[f"og_{key}"] = meta["content"]

        # Twitter Cards
        for meta in soup.find_all("meta", attrs={"name": re.compile(r"^twitter:")}):
            key = meta.get("name", "").replace("twitter:", "")
            if key and meta.get("content"):
                metadata[f"twitter_{key}"] = meta["content"]

        # Standard meta
        for meta in soup.find_all("meta", attrs={"name": True}):
            key = meta.get("name")
            if key and meta.get("content") and key not in ["twitter:card", "twitter:site"]:
                metadata[key] = meta["content"]

        # JSON-LD
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                import json
                data = json.loads(script.string)
                metadata.setdefault("json_ld", []).append(data)
            except Exception:
                pass

        # Microdata
        items = soup.find_all(attrs={"itemscope": True})
        if items:
            metadata["microdata_count"] = len(items)

        return metadata

    def _extract_links(self, soup: BeautifulSoup, base_url: str) -> List[Dict[str, str]]:
        """Extract all links from page."""
        links = []
        for a in soup.find_all("a", href=True):
            href = a["href"]
            absolute = urljoin(base_url, href)
            links.append({
                "text": a.get_text(strip=True)[:200],
                "href": absolute,
                "title": a.get("title", ""),
                "rel": a.get("rel", []),
            })
        return links[:200]  # Limit

    def _extract_images(self, soup: BeautifulSoup, base_url: str) -> List[Dict[str, str]]:
        """Extract all images from page."""
        images = []
        for img in soup.find_all("img", src=True):
            src = img["src"]
            absolute = urljoin(base_url, src)
            images.append({
                "src": absolute,
                "alt": img.get("alt", ""),
                "title": img.get("title", ""),
                "width": img.get("width", ""),
                "height": img.get("height", ""),
            })
        return images[:100]  # Limit

    def _extract_tables(self, soup: BeautifulSoup) -> List[Dict[str, Any]]:
        """Extract tables from page."""
        tables = []
        for table in soup.find_all("table"):
            rows = []
            for tr in table.find_all("tr"):
                cells = []
                for td in tr.find_all(["td", "th"]):
                    cells.append({
                        "text": td.get_text(strip=True),
                        "tag": td.name,
                        "colspan": td.get("colspan", 1),
                        "rowspan": td.get("rowspan", 1),
                    })
                if cells:
                    rows.append(cells)

            if rows:
                tables.append({
                    "rows": rows,
                    "row_count": len(rows),
                    "col_count": max(len(r) for r in rows) if rows else 0,
                })
        return tables[:20]  # Limit


# Global extractor instance
content_extractor = ContentExtractor()
