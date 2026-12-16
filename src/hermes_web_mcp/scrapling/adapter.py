"""Scrapling Integration for Adaptive Element Tracking.

Scrapling provides adaptive element tracking that survives site redesigns
by relocating elements via structural similarity.
"""

import asyncio
import logging
import json
import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from playwright.async_api import Page, Locator, ElementHandle

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class ElementSignature:
    """Unique signature for an element based on structural features."""
    tag: str
    attributes: Dict[str, str] = field(default_factory=dict)
    text_content: str = ""
    parent_signature: Optional[str] = None
    sibling_index: int = 0
    child_count: int = 0
    xpath: str = ""
    css_path: str = ""
    text_hash: str = ""
    structural_hash: str = ""
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "tag": self.tag,
            "attributes": self.attributes,
            "text_content": self.text_content[:200],
            "parent_signature": self.parent_signature,
            "sibling_index": self.sibling_index,
            "child_count": self.child_count,
            "xpath": self.xpath,
            "css_path": self.css_path,
            "text_hash": self.text_hash,
            "structural_hash": self.structural_hash,
        }
    
    @classmethod
    def from_element(cls, element: ElementHandle) -> "ElementSignature":
        """Create signature from Playwright element."""
        # This would be called via page.evaluate
        pass


@dataclass
class ElementMatch:
    """Result of element matching."""
    original_signature: str
    matched_element: Any  # ElementHandle
    similarity: float
    match_type: str  # exact, structural, fuzzy, text
    confidence: float
    alternatives: List[Tuple[Any, float]] = field(default_factory=list)


class ScraplingAdapter:
    """Adapts Scrapling's adaptive element tracking for Playwright."""
    
    def __init__(self, page: Page):
        self.page = page
        self._element_cache: Dict[str, Any] = {}
        self._signature_index: Dict[str, List[str]] = {}
    
    async def get_element_signature(self, element: ElementHandle) -> Dict[str, Any]:
        """Generate comprehensive signature for an element."""
        return await self.page.evaluate("""
            (element) => {
                const getAttributes = (el) => {
                    const attrs = {};
                    for (const attr of el.attributes) {
                        attrs[attr.name] = attr.value;
                    }
                    return attrs;
                };
                
                const getXPath = (el) => {
                    if (el.id) return '//*[@id="' + el.id + '"]';
                    if (el === document.body) return '/html/body';
                    let ix = 0;
                    const siblings = el.parentNode?.childNodes;
                    for (let i = 0; i < siblings?.length; i++) {
                        const sibling = siblings[i];
                        if (sibling === el) return getXPath(el.parentNode) + '/' + el.tagName.toLowerCase() + '[' + (ix + 1) + ']';
                        if (sibling.nodeType === 1 && sibling.tagName === el.tagName) ix++;
                    }
                    return '';
                };
                
                const getCssPath = (el) => {
                    if (!el) return '';
                    if (el.id) return '#' + el.id;
                    let path = el.tagName.toLowerCase();
                    while (el.parentElement && el.parentElement !== document.body) {
                        const parent = el.parentElement;
                        const siblings = Array.from(parent.children).filter(c => c.tagName === el.tagName);
                        if (siblings.length > 1) {
                            const index = siblings.indexOf(el) + 1;
                            path = el.tagName.toLowerCase() + ':nth-of-type(' + index + ')' + ' > ' + path;
                        } else {
                            path = el.tagName.toLowerCase() + ' > ' + path;
                        }
                        el = parent;
                    }
                    return path;
                };
                
                const getTextHash = (text) => {
                    let hash = 0;
                    for (let i = 0; i < text.length; i++) {
                        hash = ((hash << 5) - hash) + text.charCodeAt(i);
                        hash |= 0;
                    }
                    return Math.abs(hash).toString(16);
                };
                
                const attrs = getAttributes(element);
                const text = element.innerText || element.textContent || '';
                const tag = element.tagName.toLowerCase();
                
                return {
                    tag,
                    attributes: attrs,
                    textContent: text.substring(0, 500),
                    xpath: getXPath(element),
                    cssPath: getCssPath(element),
                    textHash: getTextHash(text),
                    siblingIndex: Array.from(element.parentElement?.children || []).indexOf(element),
                    childCount: element.children?.length || 0,
                };
            }
        """, element)
    
    def _compute_structural_hash(self, sig: Dict[str, Any]) -> str:
        """Compute structural hash from signature."""
        # Create a hash based on structural features only
        structural = {
            "tag": sig.get("tag"),
            "attr_keys": sorted(sig.get("attributes", {}).keys()),
            "child_count": sig.get("child_count", 0),
            "sibling_index": sig.get("sibling_index", 0),
        }
        return hashlib.sha256(json.dumps(structural, sort_keys=True).encode()).hexdigest()[:16]
    
    async def create_element_fingerprint(self, element) -> Dict[str, Any]:
        """Create a comprehensive fingerprint for an element."""
        sig = await self.get_element_signature(element)
        
        # Compute hashes
        text_hash = hashlib.sha256(sig.get("textContent", "").encode()).hexdigest()[:16]
        structural_hash = self._compute_structural_hash(sig)
        
        fingerprint = {
            **sig,
            "text_hash": text_hash,
            "structural_hash": structural_hash,
            "timestamp": datetime.utcnow().isoformat(),
        }
        
        return fingerprint
    
    async def find_element(
        self,
        original_fingerprint: Dict[str, Any],
        threshold: float = 0.7,
    ) -> Optional[Any]:
        """Find element using adaptive matching."""
        candidates = await self.page.evaluate("""
            () => {
                const elements = document.querySelectorAll('*');
                const results = [];
                for (const el of elements) {
                    if (el.offsetWidth === 0 && el.offsetHeight === 0) continue;
                    results.push({
                        tag: el.tagName.toLowerCase(),
                        id: el.id || '',
                        class: el.className || '',
                        text: (el.innerText || el.textContent || '').substring(0, 200),
                        xpath: (() => {
                            if (el.id) return '//*[@id="' + el.id + '"]';
                            if (el === document.body) return '/html/body';
                            let ix = 0;
                            const siblings = el.parentNode?.childNodes;
                            for (let i = 0; i < siblings?.length; i++) {
                                const sibling = siblings[i];
                                if (sibling === el) return getXPath(el.parentNode) + '/' + el.tagName.toLowerCase() + '[' + (ix + 1) + ']';
                                if (sibling.nodeType === 1 && sibling.tagName === el.tagName) ix++;
                            }
                            return '';
                            
                            function getXPath(el) {
                                if (el.id) return '//*[@id="' + el.id + '"]';
                                if (el === document.body) return '/html/body';
                                let ix = 0;
                                const siblings = el.parentNode?.childNodes;
                                for (let i = 0; i < siblings?.length; i++) {
                                    const sibling = siblings[i];
                                    if (sibling === el) return getXPath(el.parentNode) + '/' + el.tagName.toLowerCase() + '[' + (ix + 1) + ']';
                                    if (sibling.nodeType === 1 && sibling.tagName === el.tagName) ix++;
                                }
                                return '';
                            }
                        }
                    });
                    return results;
                }
            """)
        
        if not candidates:
            return None
        
        # Score candidates
        best_match = None
        best_score = 0.0
        
        for candidate in candidates:
            score = self._calculate_similarity(original_fingerprint, candidate)
            if score > best_score:
                best_score = score
                best_match = candidate
        
        if best_match and best_score >= threshold:
            # Return the matched element
            return await self.page.query_selector(f"xpath={best_match['xpath']}")
        
        return None
    
    def _calculate_similarity(self, orig: Dict[str, Any], candidate: Dict[str, Any]) -> float:
        """Calculate similarity between original fingerprint and candidate."""
        score = 0.0
        weights = {
            "tag": 0.2,
            "id": 0.3,
            "class": 0.15,
            "attributes": 0.15,
            "text": 0.1,
            "xpath_structure": 0.1,
        }
        
        # Tag match
        if orig.get("tag") == candidate.get("tag"):
            score += weights["tag"]
        
        # ID match (strongest)
        if orig.get("attributes", {}).get("id") and orig["attributes"]["id"] == candidate.get("id"):
            score += weights["id"]
        
        # Class similarity
        orig_classes = set(orig.get("attributes", {}).get("class", "").split())
        cand_classes = set(candidate.get("class", "").split())
        if orig_classes and cand_classes:
            class_jaccard = len(orig_classes & cand_classes) / len(orig_classes | cand_classes)
            score += weights["class"] * class_jaccard
        
        # Attribute similarity
        orig_attrs = orig.get("attributes", {})
        cand_attrs = candidate.get("attributes", {})
        if orig_attrs and cand_attrs:
            common_attrs = set(orig_attrs.keys()) & set(cand_attrs.keys())
            if common_attrs:
                attr_match = sum(1 for k in common_attrs if orig_attrs[k] == cand_attrs.get(k))
                score += weights["attributes"] * (attr_match / len(common_attrs))
        
        # Text similarity
        orig_text = orig.get("textContent", "")
        cand_text = candidate.get("text", "")
        if orig_text and cand_text:
            # Simple text similarity
            common_words = set(orig_text.split()) & set(cand_text.split())
            total_words = set(orig_text.split()) | set(cand_text.split())
            if total_words:
                text_sim = len(common_words) / len(total_words)
                score += weights["text"] * text_sim
        
        # XPath structure similarity
        orig_xpath = orig.get("xpath", "")
        cand_xpath = candidate.get("xpath", "")
        if orig_xpath and cand_xpath:
            # Compare path structure
            orig_parts = orig_xpath.split("/")
            cand_parts = cand_xpath.split("/")
            common_prefix = 0
            for o, c in zip(orig_parts, cand_parts):
                if o == c:
                    common_prefix += 1
                else:
                    break
            if orig_parts or cand_parts:
                score += weights["xpath_structure"] * (common_prefix / max(len(orig_parts), len(cand_parts)))
        
        return score
    
    async def find_by_text(
        self,
        text: str,
        threshold: float = 0.8,
        tag: Optional[str] = None,
    ) -> Optional[Any]:
        """Find element by text content with fuzzy matching."""
        candidates = await self.page.evaluate(f"""
            () => {{
                const elements = document.querySelectorAll('{tag or '*'}');
                const results = [];
                const searchText = '{text}'.toLowerCase();
                for (const el of elements) {{
                    if (el.offsetWidth === 0 && el.offsetHeight === 0) continue;
                    const text = (el.innerText || el.textContent || '').toLowerCase();
                    if (text.includes(searchText)) {{
                        results.push({{
                            xpath: getXPath(el),
                            text: el.innerText.substring(0, 500),
                            tag: el.tagName.toLowerCase(),
                            id: el.id || '',
                            class: el.className || '',
                        }});
                    }}
                    return results;
                    
                    function getXPath(el) {{
                        if (el.id) return '//*[@id="' + el.id + '"]';
                        if (el === document.body) return '/html/body';
                        let ix = 0;
                        const siblings = el.parentNode?.childNodes;
                        for (let i = 0; i < siblings?.length; i++) {{
                            const sibling = siblings[i];
                            if (sibling === el) return getXPath(el.parentNode) + '/' + el.tagName.toLowerCase() + '[' + (ix + 1) + ']';
                            if (sibling.nodeType === 1 && sibling.tagName === el.tagName) ix++;
                        }}
                        return '';
                    }}
                }}
            """)
        
        best_match = None
        best_score = 0.0
        
        for candidate in candidates:
            score = self._calculate_text_similarity(text, candidate.get("text", ""))
            if score > best_score and score >= threshold:
                best_score = score
                best_match = candidate
        
        if best_match:
            return await self.page.query_selector(f"xpath={best_match['xpath']}")
        return None
    
    def _calculate_text_similarity(self, text1: str, text2: str) -> float:
        """Calculate text similarity using Jaccard index on words."""
        words1 = set(text1.lower().split())
        words2 = set(text2.lower().split())
        
        if not words1 and not words2:
            return 1.0
        if not words1 or not words2:
            return 0.0
        
        intersection = len(words1 & words2)
        union = len(words1 | words2)
        return intersection / union if union > 0 else 0.0
    
    async def find_by_structure(
        self,
        structure: Dict[str, Any],
        threshold: float = 0.7,
    ) -> Optional[Any]:
        """Find element by structural description."""
        # structure can contain: tag, attributes, parent_structure, child_structure, sibling_structure
        pass
    
    async def wait_for_element_stable(
        self,
        selector: str,
        stability_time_ms: int = 1000,
        timeout_ms: int = 30000,
    ) -> Optional[Any]:
        """Wait for element to stabilize (stop moving/changing)."""
        start_time = time.time()
        last_signature = None
        
        while time.time() - start_time < timeout_ms / 1000:
            element = await self.page.query_selector(selector)
            if not element:
                await asyncio.sleep(0.1)
                continue
            
            current_sig = await self.create_element_fingerprint(await self.page.query_selector(selector))
            
            if last_signature and self._signatures_equal(last_signature, current_sig):
                # Element has been stable for at least one check interval
                if time.time() - start_time >= stability_time_ms / 1000:
                    return await self.page.query_selector(selector)
            
            last_signature = current_sig
            await asyncio.sleep(0.1)
        
        return None
    
    def _signatures_equal(self, sig1: Dict, sig2: Dict) -> bool:
        """Check if two signatures are effectively equal."""
        key_fields = ["tag", "attributes", "textContent", "xpath"]
        for field in key_fields:
            if sig1.get(field) != sig2.get(field):
                return False
        return True
    
    async def track_element_changes(
        self,
        selector: str,
        callback: Callable[[Dict[str, Any], Dict[str, Any]], Awaitable[None]],
        interval_ms: int = 1000,
        duration_ms: int = 60000,
    ) -> None:
        """Track element changes over time."""
        start_time = time.time()
        last_sig = None
        
        while time.time() - start_time < duration_ms / 1000:
            element = await self.page.query_selector(selector)
            if not element:
                await asyncio.sleep(interval_ms / 1000)
                continue
            
            current_sig = await self.create_element_fingerprint(
                await self.page.query_selector(selector)
            )
            
            if last_sig and not self._signatures_equal(last_sig, current_sig):
                await callback(last_sig, current_sig)
            
            last_sig = current_sig
            await asyncio.sleep(interval_ms / 1000)


class ElementTracker:
    """High-level element tracking with persistence."""
    
    def __init__(self, page: Page, storage_dir: Optional[str] = None):
        self.page = page
        self.scrapling = ScraplingAdapter(page)
        self.storage_dir = Path(storage_dir or (settings.skills_output_dir / "element_tracking"))
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.tracked_elements: Dict[str, Dict] = {}
    
    async def track(
        self,
        name: str,
        selector: str,
        strategy: str = "auto",  # auto, fingerprint, text, structure
    ) -> bool:
        """Start tracking an element."""
        element = await self.page.query_selector(selector)
        if not element:
            return False
        
        fingerprint = await self.scrapling.create_element_fingerprint(
            await self.page.query_selector(selector)
        )
        
        self.tracked_elements[name] = {
            "selector": selector,
            "fingerprint": fingerprint,
            "strategy": strategy,
            "created_at": datetime.utcnow().isoformat(),
            "last_seen": datetime.utcnow().isoformat(),
        }
        
        await self._save_tracking()
        return True
    
    async def locate(self, name: str) -> Optional[Any]:
        """Locate a tracked element."""
        if name not in self.tracked_elements:
            return None
        
        tracking = self.tracked_elements[name]
        element = await self.scrapling.find_element(tracking["fingerprint"])
        
        if element:
            tracking["last_seen"] = datetime.utcnow().isoformat()
            await self._save_tracking()
            return element
        
        return None
    
    async def _save_tracking(self) -> None:
        file_path = self.storage_dir / "tracking.json"
        with open(file_path, "w") as f:
            json.dump(self.tracked_elements, f, indent=2, default=str)
    
    async def load_tracking(self) -> None:
        file_path = self.storage_dir / "tracking.json"
        if file_path.exists():
            with open(file_path) as f:
                self.tracked_elements = json.load(f)


# Global tracker factory
def create_element_tracker(page: Page, storage_dir: Optional[str] = None) -> ElementTracker:
    return ElementTracker(page, storage_dir)


async def find_element_adaptive(
    page: Page,
    original_fingerprint: Dict[str, Any],
    threshold: float = 0.7,
) -> Optional[Any]:
    """Find element using adaptive fingerprint matching."""
    scrapling = ScraplingAdapter(page)
    return await scrapling.find_element(original_fingerprint, threshold)


async def find_by_text_fuzzy(
    page: Page,
    text: str,
    threshold: float = 0.8,
    tag: Optional[str] = None,
) -> Optional[Any]:
    """Find element by fuzzy text matching."""
    scrapling = ScraplingAdapter(page)
    return await scrapling.find_by_text(text, threshold, tag)


async def wait_for_element_stable(
    page: Page,
    selector: str,
    stability_time_ms: int = 1000,
    timeout_ms: int = 30000,
) -> Optional[Any]:
    """Wait for element to stabilize."""
    scrapling = ScraplingAdapter(page)
    return await scrapling.wait_for_element_stable(selector, stability_time_ms, timeout_ms)
