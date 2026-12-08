import copy
import json
import re
from typing import Any, Dict, Type, TypeVar
from pydantic import BaseModel, ValidationError

from app.llm.exceptions import ProviderOutputParsingError

T = TypeVar("T", bound=BaseModel)


def normalize_list_field(value: Any) -> Any:
    """Normalize null/None string placeholders on LLM list fields to [], rejecting arbitrary text."""
    if value is None:
        return []
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"none", "null", ""}:
            return []
        raise ValueError(f"Expected list, received: {value!r}")
    if not isinstance(value, list):
        raise ValueError(f"Expected list, received: {type(value).__name__}")
    return value


def extract_json_payload(text_content: str) -> Any:
    """Extract and parse JSON from raw or markdown-fenced LLM output."""
    clean = text_content.strip()
    fence_match = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", clean, flags=re.IGNORECASE)
    if fence_match:
        clean = fence_match.group(1).strip()
    return json.loads(clean)


def parse_structured_output(text_content: str, response_model: Type[T], provider_label: str) -> T:
    """Parse JSON response text and validate against the target Pydantic model."""
    try:
        data = extract_json_payload(text_content)
        return response_model.model_validate(data)
    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
        raise ProviderOutputParsingError(f"Failed to parse {provider_label} output: {str(exc)}") from exc


def sanitize_gemini_schema(raw_schema: Dict[str, Any]) -> Dict[str, Any]:
    """
    Transform a Pydantic JSON Schema into a Gemini Developer API-compatible schema:
    - Inline-resolves $ref / $defs
    - Strips unsupported keywords (additionalProperties, $schema, $defs, default, const)
    - Converts nullable anyOf unions to OpenAPI-style nullable: True
    - Ensures object nodes with empty properties define concrete keys
    """
    defs = raw_schema.get("$defs") or raw_schema.get("definitions") or {}
    unsupported_keys = {"$schema", "$defs", "definitions", "additionalProperties", "default", "const"}

    def _transform(node: Any, field_name: str = "") -> Any:
        if not isinstance(node, dict):
            return node

        # Resolve local $ref definitions inline
        if "$ref" in node:
            ref = node["$ref"]
            ref_name = ref.split("/")[-1]
            resolved = copy.deepcopy(defs.get(ref_name, {}))
            merged = {k: v for k, v in node.items() if k != "$ref"}
            resolved.update(merged)
            return _transform(resolved, field_name=field_name)

        # Collapse Optional[T] represented as anyOf: [{...}, {"type": "null"}]
        if "anyOf" in node and isinstance(node["anyOf"], list):
            non_null = [b for b in node["anyOf"] if not (isinstance(b, dict) and b.get("type") == "null")]
            has_null = len(non_null) < len(node["anyOf"])
            if len(non_null) == 1:
                collapsed = copy.deepcopy(non_null[0])
                for meta_key in ("title", "description"):
                    if meta_key in node and meta_key not in collapsed:
                        collapsed[meta_key] = node[meta_key]
                transformed = _transform(collapsed, field_name=field_name)
                if has_null and isinstance(transformed, dict):
                    transformed["nullable"] = True
                return transformed

        out: Dict[str, Any] = {}
        for key, val in node.items():
            if key in unsupported_keys:
                continue
            if key == "properties" and isinstance(val, dict):
                out["properties"] = {
                    prop_k: _transform(prop_v, field_name=prop_k)
                    for prop_k, prop_v in val.items()
                }
            elif key == "items":
                if isinstance(val, list):
                    out["items"] = [_transform(item, field_name=field_name) for item in val]
                else:
                    out["items"] = _transform(val, field_name=field_name)
            elif key == "anyOf" and isinstance(val, list):
                out["anyOf"] = [_transform(branch, field_name=field_name) for branch in val]
            else:
                out[key] = copy.deepcopy(val)

        # Convert Literal/const to enum supported by Gemini
        if "const" in node and "enum" not in out:
            const_val = node["const"]
            out["enum"] = [const_val]
            if "type" not in out:
                if isinstance(const_val, bool):
                    out["type"] = "boolean"
                elif isinstance(const_val, int):
                    out["type"] = "integer"
                elif isinstance(const_val, float):
                    out["type"] = "number"
                else:
                    out["type"] = "string"

        # Gemini Developer API rejects OBJECT schemas without non-empty properties
        if out.get("type") == "object" and not out.get("properties"):
            if field_name.lower() == "evidence" or str(out.get("title", "")).lower() == "evidence":
                out["properties"] = {
                    "source": {"type": "string"},
                    "claim": {"type": "string"},
                }
                out["required"] = ["source", "claim"]
            else:
                out["properties"] = {
                    "value": {"type": "string"},
                }

        if "required" in out and isinstance(out["required"], list) and "properties" in out:
            valid_props = set(out["properties"].keys())
            out["required"] = [req for req in out["required"] if req in valid_props]

        return out

    return _transform(raw_schema)
