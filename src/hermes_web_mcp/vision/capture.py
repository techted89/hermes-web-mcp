"""Camoufox visual capture and image preprocessing."""

import base64
import os
from typing import Any, Dict, List, Optional

from .schemas import ImageInput


class VisionCapture:
    async def capture_from_image_input(self, img: ImageInput, page: Any = None) -> str:
        """Return a data:image/...;base64,... URI for the given ImageInput."""
        st = img.source_type
        if st == "base64":
            val = img.value
            if val.startswith("data:"):
                return val
            # assume raw base64 png
            return f"data:image/png;base64,{val}"
        if st == "url":
            import httpx
            async with httpx.AsyncClient() as c:
                r = await c.get(img.value)
                r.raise_for_status()
                b64 = base64.b64encode(r.content).decode()
                ct = r.headers.get("content-type", "image/png").split(";")[0]
                return f"data:{ct};base64,{b64}"
        if st == "file_path":
            with open(img.value, "rb") as f:
                data = f.read()
            ext = os.path.splitext(img.value)[1].lower().lstrip(".")
            mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}.get(ext, "image/png")
            return f"data:{mime};base64,{base64.b64encode(data).decode()}"
        if st.startswith("camoufox"):
            if page is None:
                raise RuntimeError("Camoufox page object required for camoufox_* source types")
            if st == "camoufox_viewport":
                png = await page.screenshot(full_page=False)
            elif st == "camoufox_fullpage":
                png = await page.screenshot(full_page=True)
            elif st == "camoufox_selector":
                el = await page.query_selector(img.value)
                if el is None:
                    raise RuntimeError(f"Selector not found: {img.value}")
                await el.scroll_into_view_if_needed()
                png = await el.screenshot()
            else:
                raise ValueError(f"Unknown source_type: {st}")
            return f"data:image/png;base64,{base64.b64encode(png).decode()}"
        raise ValueError(f"Unsupported source_type: {st}")

    async def build_messages(self, req, page=None) -> List[Dict[str, Any]]:
        from .schemas import build_system_prompt
        uris = []
        for img in req.images:
            uri = await self.capture_from_image_input(img, page=page)
            uris.append(uri)
        content = [{"type": "text", "text": f"Context:\n{req.context}\n\nInstructions:\n{req.instructions}"}]
        for uri in uris:
            content.append({"type": "image_url", "image_url": {"url": uri, "detail": req.detail}})
        messages = [
            {"role": "system", "content": build_system_prompt(req.output_schema)},
            {"role": "user", "content": content},
        ]
        return messages


vision_capture = VisionCapture()
