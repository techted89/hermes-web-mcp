"""Vision request/response schemas and structured comprehension contract."""

import json
from typing import Any, Dict, List, Optional, Literal
from pydantic import BaseModel, Field


class VisionResponse(BaseModel):
    summary: str = ""
    layout_and_composition: Dict[str, Any] = Field(default_factory=dict)
    verbatim_text_and_characters: List[Dict[str, Any]] = Field(default_factory=list)
    visual_details_and_states: Dict[str, Any] = Field(default_factory=dict)
    context_alignment: Dict[str, Any] = Field(default_factory=dict)
    confidence: float = 0.5
    raw_response: Optional[str] = None
    parse_error: Optional[str] = None

class ImageInput(BaseModel):
    source_type: Literal[
        "camoufox_viewport", "camoufox_fullpage", "camoufox_selector",
        "base64", "url", "file_path",
    ] = "base64"
    value: str
    label: Optional[str] = None


class VisionRequest(BaseModel):
    images: List[ImageInput]
    context: str
    instructions: str
    output_schema: Optional[Any] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    mode: Literal["sync", "async"] = "sync"
    detail: Literal["low", "high", "auto"] = "high"
    max_tokens: int = 2048
    temperature: float = 0.1


class VisualComprehensionSchema(BaseModel):
    summary: str = ""
    layout_and_composition: Dict[str, Any] = Field(default_factory=dict)
    verbatim_text_and_characters: List[Dict[str, Any]] = Field(default_factory=list)
    visual_details_and_states: Dict[str, Any] = Field(default_factory=dict)
    context_alignment: Dict[str, Any] = Field(default_factory=dict)
    confidence: float = 0.5


DEFAULT_VISUAL_COMPREHENSION_SCHEMA = {
    "summary": "Concise factual summary of what the image shows relative to the provided context.",
    "layout_and_composition": {
        "regions": [],
        "spatial_relationships": "",
    },
    "verbatim_text_and_characters": [],
    "visual_details_and_states": {
        "colors_and_styles": "",
        "indicators_and_symbols": "",
        "objects_and_counts": "",
    },
    "context_alignment": {
        "answers_question": "",
        "evidence": "",
        "ambiguities_or_occlusions": [],
    },
    "confidence": 0.95,
}


VISUAL_COMPREHENSION_PROMPT = """You are a precise visual analysis engine. Analyze the provided image(s) and return ONLY valid JSON matching this schema:

{
  "summary": "Concise factual summary of what the image shows relative to the provided context.",
  "layout_and_composition": {
    "regions": [
      {"location": "top-left | top-center | center | bottom-right | exact grid description",
       "element_type": "text | diagram | chart | table | ui_control | photo | icon | equation",
       "description": "Detailed factual description of this region."}
    ],
    "spatial_relationships": "How elements relate spatially (arrows, labels pointing to nodes, sequence order, alignment)."
  },
  "verbatim_text_and_characters": [
    {"text": "Exact OCR text, numbers, symbols, labels, or code visible in the image.",
     "location": "Where this text appears.",
     "formatting_notes": "Bold, highlighted, circled, crossed out, color-coded, subscript/superscript."}
  ],
  "visual_details_and_states": {
    "colors_and_styles": "Relevant color distinctions, legends, shading, or borders.",
    "indicators_and_symbols": "Checkmarks, warnings, selected radio buttons, arrows, trend directions.",
    "objects_and_counts": "Exact counts of distinct visual items requested by the context."
  },
  "context_alignment": {
    "answers_question": "Direct answer or factual extraction addressing the exact injected context/question.",
    "evidence": "Specific visual proof from the regions/OCR above supporting the answer.",
    "ambiguities_or_occlusions": "List anything blurry, cropped, cut off, or uncertain. Empty list if crystal clear."
  },
  "confidence": 0.95
}

RULES:
- Return ONLY valid JSON. No markdown, no code fences, no explanation.
- Be factual. Do not hallucinate. If uncertain, lower confidence and list ambiguities.
- Extract ALL visible text verbatim including small labels, numbers, and symbols.
"""


def build_system_prompt(output_schema: Optional[Any] = None) -> str:
    if output_schema is None:
        return VISUAL_COMPREHENSION_PROMPT
    schema_str = json.dumps(output_schema, indent=2) if not isinstance(output_schema, str) else output_schema
    return f"""You are a precise visual analysis engine. Analyze the provided image(s) and return ONLY valid JSON matching this schema:

{schema_str}

RULES:
- Return ONLY valid JSON. No markdown, no code fences, no explanation.
- Be factual. Do not hallucinate. If uncertain, lower confidence and list ambiguities.
"""


def parse_vision_response(raw: str) -> Dict[str, Any]:
    """Strip markdown fences and parse JSON. Falls back to raw_response dict."""
    text = raw.strip()
    # strip code fences
    if text.startswith("```"):
        lines = text.split("\n")
        # remove first and last fence lines
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    # find first { ... }
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start:end + 1]
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return {"raw_response": raw, "parse_error": "invalid JSON", "confidence": 0.5}

    if not isinstance(data, dict):
        return {"raw_response": raw, "parse_error": "response is not a JSON object", "confidence": 0.5}

    # Coerce into the typed VisionResponse contract
    try:
        coerced = {
            "summary": str(data.get("summary", "")),
            "layout_and_composition": data.get("layout_and_composition", {}) or {},
            "verbatim_text_and_characters": data.get("verbatim_text_and_characters", []) or [],
            "visual_details_and_states": data.get("visual_details_and_states", {}) or {},
            "context_alignment": data.get("context_alignment", {}) or {},
            "confidence": float(data.get("confidence", 0.5)),
        }
        # Preserve extra fields as raw_response for traceability
        extra = {k: v for k, v in data.items() if k not in coerced}
        if extra:
            coerced["raw_response"] = json.dumps(extra, default=str)
        # Validate through Pydantic (raises on bad types)
        validated = VisionResponse(**coerced)
        return validated.model_dump()
    except Exception as e:
        return {"raw_response": raw, "parse_error": f"schema coercion failed: {e}", "confidence": 0.5}
