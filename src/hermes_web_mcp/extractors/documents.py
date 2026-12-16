"""Document extraction (PDF, DOCX, etc.) for extracted content."""

import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)


@dataclass
class DocumentContent:
    """Extracted document content."""
    content: str
    markdown: str
    metadata: Dict[str, Any]
    pages: int = 0
    success: bool = True
    error: Optional[str] = None


class DocumentExtractor:
    """Extract text from various document formats."""

    def __init__(self):
        self.timeout = 30.0

    async def extract_from_url(
        self,
        url: str,
        client: Optional[httpx.AsyncClient] = None,
    ) -> DocumentContent:
        """Download and extract document from URL."""
        try:
            # Download
            if client is None:
                async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as c:
                    resp = await c.get(url)
                    resp.raise_for_status()
                    content = resp.content
                    content_type = resp.headers.get("content-type", "")
            else:
                resp = await client.get(url)
                resp.raise_for_status()
                content = resp.content
                content_type = resp.headers.get("content-type", "")

            # Determine type from URL or content-type
            if url.lower().endswith(".pdf") or "pdf" in content_type:
                return self.extract_pdf(content)
            elif url.lower().endswith((".docx", ".doc")) or "word" in content_type:
                return self.extract_docx(content)
            else:
                return DocumentContent(
                    content="",
                    markdown="",
                    metadata={"content_type": content_type},
                    success=False,
                    error=f"Unsupported document type: {content_type}",
                )

        except Exception as e:
            logger.error(f"Document extraction from URL failed: {e}")
            return DocumentContent(
                content="",
                markdown="",
                metadata={},
                success=False,
                error=str(e),
            )

    def extract_pdf(self, content: bytes) -> DocumentContent:
        """Extract text from PDF."""
        try:
            import pdfplumber
            
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                tmp.write(content)
                tmp_path = tmp.name

            try:
                full_text = []
                markdown_parts = []
                metadata = {}

                with pdfplumber.open(tmp_path) as pdf:
                    metadata = pdf.metadata or {}
                    metadata["page_count"] = len(pdf.pages)

                    for i, page in enumerate(pdf.pages):
                        text = page.extract_text()
                        if text:
                            full_text.append(text)
                            markdown_parts.append(f"## Page {i+1}\n\n{text}")

                        # Extract tables
                        tables = page.extract_tables()
                        for table in tables:
                            if table:
                                md_table = self._table_to_markdown(table)
                                markdown_parts.append(md_table)

                return DocumentContent(
                    content="\n\n".join(full_text),
                    markdown="\n\n".join(markdown_parts),
                    metadata=metadata,
                    pages=metadata.get("page_count", 0),
                    success=True,
                )
            finally:
                Path(tmp_path).unlink(missing_ok=True)

        except Exception as e:
            logger.error(f"PDF extraction failed: {e}")
            return DocumentContent(
                content="",
                markdown="",
                metadata={},
                success=False,
                error=str(e),
            )

    def extract_docx(self, content: bytes) -> DocumentContent:
        """Extract text from DOCX."""
        try:
            from docx import Document
            from docx.table import Table
            
            with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
                tmp.write(content)
                tmp_path = tmp.name

            try:
                full_text = []
                markdown_parts = []
                metadata = {}

                doc = Document(tmp_path)
                
                # Extract core properties
                props = doc.core_properties
                metadata = {
                    "title": props.title or "",
                    "author": props.author or "",
                    "created": props.created.isoformat() if props.created else "",
                    "modified": props.modified.isoformat() if props.modified else "",
                    "subject": props.subject or "",
                    "keywords": props.keywords or "",
                }

                for element in doc.element.body:
                    if element.tag.endswith("}p"):  # Paragraph
                        # Find corresponding paragraph
                        for para in doc.paragraphs:
                            if para._element is element:
                                text = para.text.strip()
                                if text:
                                    style = para.style.name if para.style else "Normal"
                                    if style.startswith("Heading"):
                                        level = int(style[-1]) if style[-1].isdigit() else 1
                                        markdown_parts.append(f"{'#' * level} {text}")
                                    else:
                                        markdown_parts.append(text)
                                    full_text.append(text)
                                break
                    
                    elif element.tag.endswith("}tbl"):  # Table
                        # Find corresponding table
                        for table in doc.tables:
                            if table._element is element:
                                md_table = self._docx_table_to_markdown(table)
                                markdown_parts.append(md_table)
                                # Also add to text
                                for row in table.rows:
                                    full_text.append(" | ".join(cell.text for cell in row.cells))
                                break

                return DocumentContent(
                    content="\n\n".join(full_text),
                    markdown="\n\n".join(markdown_parts),
                    metadata=metadata,
                    success=True,
                )
            finally:
                Path(tmp_path).unlink(missing_ok=True)

        except Exception as e:
            logger.error(f"DOCX extraction failed: {e}")
            return DocumentContent(
                content="",
                markdown="",
                metadata={},
                success=False,
                error=str(e),
            )

    def _table_to_markdown(self, table: List[List[str]]) -> str:
        """Convert table to markdown."""
        if not table:
            return ""
        
        # Clean cells
        clean_table = [[cell.replace("\n", " ").strip() if cell else "" for cell in row] for row in table]
        
        if not clean_table:
            return ""
        
        # Header
        header = clean_table[0]
        lines = ["| " + " | ".join(header) + " |"]
        lines.append("| " + " | ".join(["---"] * len(header)) + " |")
        
        # Rows
        for row in clean_table[1:]:
            # Pad row to match header length
            padded = row + [""] * (len(header) - len(row))
            lines.append("| " + " | ".join(padded[:len(header)]) + " |")
        
        return "\n".join(lines)

    def _docx_table_to_markdown(self, table: 'Table') -> str:
        """Convert python-docx table to markdown."""
        rows = []
        for row in table.rows:
            rows.append([cell.text.strip() for cell in row.cells])
        return self._table_to_markdown(rows)


# Global document extractor
document_extractor = DocumentExtractor()
