"""HAR/WARC Archiver for Out-of-Band TLS Traffic Inspection & Replay.

Captures full HTTP Archive (HAR) traces, GraphQL/REST JSON payloads,
and auth tokens cleanly outside the page's JavaScript execution context.
"""

import asyncio
import gzip
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Callable, Awaitable

from playwright.async_api import Page, BrowserContext, Route, Request, Response

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class HAREntry:
    """Single HAR entry."""
    startedDateTime: str
    time: float
    request: Dict[str, Any]
    response: Optional[Dict[str, Any]] = None
    cache: Dict[str, Any] = field(default_factory=dict)
    timings: Dict[str, float] = field(default_factory=dict)
    serverIPAddress: str = ""
    connection: str = ""
    pageref: str = ""


@dataclass
class HARLog:
    """HAR log container."""
    version: str = "1.2"
    creator: Dict[str, str] = field(default_factory=lambda: {
        "name": "Hermes Web MCP",
        "version": "1.0",
    })
    entries: List[Dict[str, Any]] = field(default_factory=list)
    pages: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class WARCRecord:
    """WARC record."""
    record_type: str  # warcinfo, request, response, metadata
    target_uri: str
    date: str
    content_type: str
    payload: bytes
    headers: Dict[str, str] = field(default_factory=dict)
    record_id: str = field(default_factory=lambda: f"<urn:uuid:{uuid.uuid4()}>")
    concurrent_to: Optional[str] = None


class HARCapture:
    """Captures HTTP traffic as HAR format."""
    
    def __init__(self, page: Page, page_id: str = ""):
        self.page = page
        self.page_id = page_id or f"page_{uuid.uuid4().hex[:8]}"
        self.entries: List[HAREntry] = []
        self.page_info: Dict[str, Any] = {
            "id": self.page_id,
            "startedDateTime": datetime.utcnow().isoformat() + "Z",
            "title": "",
        }
        self._request_map: Dict[str, HAREntry] = {}
        self._setup_listeners()
    
    def _setup_listeners(self):
        """Set up request/response listeners."""
        self.page.on("request", self._on_request)
        self.page.on("response", self._on_response)
        self.page.on("requestfailed", self._on_request_failed)
        self.page.on("requestfinished", self._on_request_finished)
    
    def _on_request(self, request: Request):
        """Capture request."""
        request_id = request._request_id if hasattr(request, '_request_id') else str(uuid.uuid4())
        
        entry = HAREntry(
            startedDateTime=datetime.utcnow().isoformat() + "Z",
            time=0,
            request={
                "method": request.method,
                "url": request.url,
                "httpVersion": "HTTP/1.1",
                "headers": [
                    {"name": k, "value": v}
                    for k, v in request.headers.items()
                ],
                "queryString": [
                    {"name": k, "value": v}
                    for k, v in request.url.split("?")[-1].split("&") if "=" in k
                ] if "?" in request.url else [],
                "cookies": [
                    {"name": k, "value": v}
                    for k, v in request.headers.get("cookie", "").split("; ")
                ] if "cookie" in request.headers else [],
                "headersSize": -1,
                "bodySize": len(request.post_data) if request.post_data else 0,
            },
        )
        
        if request.post_data:
            entry.request["postData"] = {
                "mimeType": request.headers.get("content-type", ""),
                "text": request.post_data,
            }
        
        self._request_map[request_id] = entry
    
    def _on_response(self, response: Response):
        """Capture response."""
        request = response.request
        request_id = request._request_id if hasattr(request, '_request_id') else None
        
        if request_id and request_id in self._request_map:
            entry = self._request_map[request_id]
            entry.response = {
                "status": response.status,
                "statusText": "",
                "httpVersion": "HTTP/1.1",
                "headers": [
                    {"name": k, "value": v}
                    for k, v in response.headers.items()
                ],
                "cookies": [
                    {"name": c["name"], "value": c["value"], "domain": c.get("domain", ""), "path": c.get("path", "/")}
                    for c in response.headers.get("set-cookie", "").split(", ") if "=" in c
                ],
                "content": {
                    "size": len(response.body()) if response.body() else 0,
                    "mimeType": response.headers.get("content-type", ""),
                    "compression": 0,
                },
                "headersSize": -1,
                "bodySize": len(response.body()) if response.body() else 0,
            }
            
            # Calculate timing
            if response.timing:
                entry.timings = {
                    "blocked": response.timing.get("blocked", -1),
                    "dns": response.timing.get("dns", -1),
                    "connect": response.timing.get("connect", -1),
                    "send": response.timing.get("send", -1),
                    "wait": response.timing.get("wait", -1),
                    "receive": response.timing.get("receive", -1),
                    "ssl": response.timing.get("ssl", -1),
                }
            
            entry.time = response.timing.get("total", 0) if response.timing else 0
    
    def _on_request_failed(self, request: Request):
        """Handle failed request."""
        request_id = request._request_id if hasattr(request, '_request_id') else None
        if request_id and request_id in self._request_map:
            entry = self._request_map[request_id]
            entry.response = {
                "status": 0,
                "statusText": request.failure.error_text if request.failure else "Failed",
            }
    
    def _on_request_finished(self, request: Request):
        """Clean up finished request."""
        request_id = request._request_id if hasattr(request, '_request_id') else None
        if request_id and request_id in self._request_map:
            entry = self._request_map.pop(request_id)
            self.entries.append(entry)
    
    def to_har(self) -> Dict[str, Any]:
        """Export as HAR format."""
        # Finalize any pending entries
        for entry in self._request_map.values():
            if entry not in self.entries:
                self.entries.append(entry)
        
        return {
            "log": {
                "version": "1.2",
                "creator": {
                    "name": "Hermes Web MCP",
                    "version": "1.0",
                },
                "browser": {
                    "name": "Firefox",
                    "version": "Camoucat",
                },
                "pages": [self.page_info],
                "entries": [asdict(e) for e in self.entries],
            }
        }
    
    def save_har(self, path: str, compress: bool = False) -> str:
        """Save HAR to file."""
        har = self.to_har()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        
        if compress:
            if not path.suffix.endswith(".gz"):
                path = path.with_suffix(path.suffix + ".gz")
            with gzip.open(path, "wt", encoding="utf-8") as f:
                json.dump(har, f, indent=2)
        else:
            if not path.suffix.endswith(".har"):
                path = path.with_suffix(".har")
            with open(path, "w") as f:
                json.dump(har, f, indent=2)
        
        return str(path)


class WARCCapture:
    """Captures HTTP traffic as WARC format."""
    
    def __init__(self, page: Page, page_id: str = ""):
        self.page = page
        self.page_id = page_id or f"page_{uuid.uuid4().hex[:8]}"
        self.records: List[WARCRecord] = []
        self._setup_listeners()
    
    def _setup_listeners(self):
        self.page.on("request", self._on_request)
        self.page.on("response", self._on_response)
    
    def _on_request(self, request):
        """Capture request as WARC request record."""
        record = WARCRecord(
            record_type="request",
            target_uri=request.url,
            date=datetime.utcnow().isoformat() + "Z",
            content_type="application/http",
            payload=self._format_request(request).encode(),
            headers={
                "WARC-Type": "request",
                "WARC-Target-URI": request.url,
                "WARC-Date": datetime.utcnow().isoformat() + "Z",
                "Content-Type": "application/http",
            },
        )
        self.records.append(record)
    
    def _on_response(self, response):
        """Capture response as WARC response record."""
        request = response.request
        
        record = WARCRecord(
            record_type="response",
            target_uri=response.url,
            date=datetime.utcnow().isoformat() + "Z",
            content_type="application/http",
            payload=self._format_response(response).encode(),
            headers={
                "WARC-Type": "response",
                "WARC-Target-URI": response.url,
                "WARC-Date": datetime.utcnow().isoformat() + "Z",
                "WARC-Concurrent-To": f"<urn:uuid:{uuid.uuid4()}>",
                "Content-Type": "application/http",
            },
        )
        self.records.append(record)
    
    def _format_request(self, request) -> str:
        """Format request as HTTP message."""
        lines = [f"{request.method} {request.url} HTTP/1.1"]
        for k, v in request.headers.items():
            lines.append(f"{k}: {v}")
        lines.append("")
        if request.post_data:
            lines.append(request.post_data)
        return "\r\n".join(lines) + "\r\n"
    
    def _format_response(self, response) -> str:
        """Format response as HTTP message."""
        lines = [f"HTTP/1.1 {response.status}"]
        for k, v in response.headers.items():
            lines.append(f"{k}: {v}")
        lines.append("")
        # Body would be added if available
        return "\r\n".join(lines) + "\r\n"
    
    def save_warc(self, path: str, compress: bool = True) -> str:
        """Save WARC to file (gzipped by default)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        
        if compress and not path.suffix.endswith(".gz"):
            path = path.with_suffix(path.suffix + ".gz")
        
        with gzip.open(path, "wb") if compress else open(path, "wb") as f:
            for record in self.records:
                # Write WARC record
                # WARC format: header + payload + newline
                header_lines = [
                    f"WARC/1.0",
                    f"WARC-Type: {record.record_type}",
                    f"WARC-Target-URI: {record.target_uri}",
                    f"WARC-Date: {record.date}",
                    f"Content-Type: {record.content_type}",
                    f"Content-Length: {len(record.payload)}",
                    f"WARC-Record-ID: {record.record_id}",
                ]
                
                for k, v in record.headers.items():
                    if k not in ["WARC-Type", "WARC-Target-URI", "WARC-Date", "Content-Type"]:
                        header_lines.append(f"{k}: {v}")
                
                if record.concurrent_to:
                    header_lines.append(f"WARC-Concurrent-To: {record.concurrent_to}")
                
                header = "\r\n".join(header_lines) + "\r\n\r\n"
                f.write(header.encode())
                f.write(record.payload)
                f.write(b"\r\n\r\n")
        
        return str(path)


class TrafficArchiver:
    """High-level traffic archiver combining HAR and WARC."""
    
    def __init__(
        self,
        page: Page,
        storage_dir: Optional[str] = None,
        auto_save: bool = True,
        save_interval: int = 30,  # seconds
    ):
        self.page = page
        self.storage_dir = Path(storage_dir or settings.skills_output_dir / "archives")
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.auto_save = auto_save
        self.save_interval = save_interval
        self._save_task: Optional[asyncio.Task] = None
        
        self.har_capture = HARCapture(page)
        self.warc_capture = WARCCapture(page)
    
    async def start(self):
        """Start automatic saving."""
        if self.auto_save:
            self._save_task = asyncio.create_task(self._auto_save_loop())
    
    async def stop(self):
        """Stop and save final archive."""
        if self._save_task:
            self._save_task.cancel()
            try:
                await self._save_task
            except asyncio.CancelledError:
                pass
        await self.save()
    
    async def save(self, base_name: Optional[str] = None) -> Dict[str, str]:
        """Save both HAR and WARC archives."""
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        base = base_name or f"archive_{uuid.uuid4().hex[:8]}"
        
        har_path = self.storage_dir / f"{base}_{timestamp}.har.gz"
        warc_path = self.storage_dir / f"{base}_{timestamp}.warc.gz"
        
        har_saved = self.har_capture.save_har(str(har_path), compress=True)
        warc_saved = self.warc_capture.save_warc(str(warc_path), compress=True)
        
        return {
            "har": har_saved,
            "warc": warc_saved,
            "entries": len(self.har_capture.entries),
            "warc_records": len(self.warc_capture.records),
        }
    
    async def _auto_save_loop(self):
        """Periodic auto-save loop."""
        while True:
            try:
                await asyncio.sleep(self.save_interval)
                await self.save()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Auto-save failed: {e}")
    
    def get_har(self) -> Dict[str, Any]:
        """Get current HAR data."""
        return self.har_capture.to_har()
    
    def get_warc_records(self) -> List[Dict[str, Any]]:
        """Get WARC records as dicts."""
        return [asdict(r) for r in self.warc_capture.records]


class TrafficInspector:
    """Inspects and filters captured traffic."""
    
    def __init__(self, har: Dict[str, Any]):
        self.har = har
        self.entries = har.get("log", {}).get("entries", [])
    
    def filter_by_domain(self, domain: str) -> List[Dict]:
        """Filter entries by domain."""
        results = []
        for entry in self.entries:
            url = entry.get("request", {}).get("url", "")
            if domain in url:
                results.append(entry)
        return results
    
    def filter_by_status(self, status_codes: List[int]) -> List[Dict]:
        """Filter entries by response status codes."""
        results = []
        for entry in self.entries:
            status = entry.get("response", {}).get("status")
            if status in status_codes:
                results.append(entry)
        return results
    
    def filter_by_mime_type(self, mime_types: List[str]) -> List[Dict]:
        """Filter by response MIME type."""
        results = []
        for entry in self.entries:
            mime = entry.get("response", {}).get("content", {}).get("mimeType", "")
            if any(mt in mime for mt in mime_types):
                results.append(entry)
        return results
    
    def get_graphql_requests(self) -> List[Dict]:
        """Extract GraphQL requests."""
        results = []
        for entry in self.entries:
            req = entry.get("request", {})
            if req.get("postData", {}).get("mimeType") == "application/json":
                try:
                    data = json.loads(req["postData"].get("text", "{}"))
                    if "query" in data or "mutation" in data:
                        results.append(entry)
                except:
                    pass
        return results
    
    def get_auth_requests(self) -> List[Dict]:
        """Find requests with authentication."""
        results = []
        auth_headers = ["authorization", "cookie", "x-api-key", "x-auth-token", "bearer"]
        for entry in self.entries:
            req = entry.get("request", {})
            headers = {h["name"].lower(): h["value"] for h in req.get("headers", [])}
            if any(h in headers for h in auth_headers):
                results.append(entry)
        return results
    
    def get_failed_requests(self) -> List[Dict]:
        """Get failed requests (4xx, 5xx, or failed)."""
        results = []
        for entry in self.entries:
            resp = entry.get("response", {})
            status = resp.get("status", 0)
            if status >= 400 or not resp:
                results.append(entry)
        return results
    
    def get_slow_requests(self, threshold_ms: float = 1000) -> List[Dict]:
        """Get requests slower than threshold."""
        results = []
        for entry in self.entries:
            if entry.get("time", 0) > threshold_ms:
                results.append(entry)
        return sorted(results, key=lambda e: e.get("time", 0), reverse=True)
    
    def get_stats(self) -> Dict[str, Any]:
        """Get traffic statistics."""
        total = len(self.entries)
        if total == 0:
            return {}
        
        statuses = {}
        mime_types = {}
        domains = {}
        total_time = 0
        total_size = 0
        
        for entry in self.entries:
            # Status codes
            status = entry.get("response", {}).get("status", 0)
            statuses[status] = statuses.get(status, 0) + 1
            
            # MIME types
            mime = entry.get("response", {}).get("content", {}).get("mimeType", "unknown")
            mime_types[mime] = mime_types.get(mime, 0) + 1
            
            # Domains
            from urllib.parse import urlparse
            url = entry.get("request", {}).get("url", "")
            domain = urlparse(url).netloc
            domains[domain] = domains.get(domain, 0) + 1
            
            # Timing
            total_time += entry.get("time", 0)
            
            # Size
            total_size += resp.get("bodySize", 0) if (resp := entry.get("response")) else 0
        
        return {
            "total_requests": total,
            "status_codes": statuses,
            "mime_types": mime_types,
            "top_domains": dict(sorted(domains.items(), key=lambda x: -x[1])[:10]),
            "avg_latency_ms": total_time / total if total > 0 else 0,
            "total_transfer_bytes": total_size,
        }


# Global archive manager
archive_manager = {}


async def start_archive(
    page: Page,
    storage_dir: Optional[str] = None,
    auto_save: bool = True,
) -> TrafficArchiver:
    """Start traffic archiving for a page."""
    archiver = TrafficArchiver(page, storage_dir)
    await archiver.start()
    return archiver


async def capture_har(page: Page, path: str, compress: bool = True) -> str:
    """Capture HAR for a single page load."""
    capture = HARCapture(page)
    # Wait for network idle
    await page.wait_for_load_state("networkidle")
    return capture.save_har(path, compress)


async def capture_warc(page: Page, path: str, compress: bool = True) -> str:
    """Capture WARC for a single page load."""
    capture = WARCCapture(page)
    await page.wait_for_load_state("networkidle")
    return capture.save_warc(path, compress)


async def capture_traffic(
    page: Page,
    storage_dir: Optional[str] = None,
    base_name: str = "archive",
) -> Dict[str, str]:
    """Capture full traffic (HAR + WARC) for a page."""
    archiver = TrafficArchiver(page, storage_dir)
    await archiver.start()
    
    # Wait for network idle
    await page.wait_for_load_state("networkidle")
    
    return await archiver.save(base_name)
