import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.genai import types
from pydantic import ValidationError

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.llm.exceptions import ProviderOutputParsingError
from app.llm.parsers import normalize_list_field, parse_structured_output, sanitize_gemini_schema
from app.llm.providers.gemini import GeminiProvider
from app.llm.providers.groq import GroqProvider
from app.llm.schemas import LLMRequest, LLMTask
from app.schemas.agent_contracts import (
    ContentInvestigatorOutput,
    FinalDecisionOutput,
    RecruiterInvestigatorOutput,
    ThreatIntelligenceOutput,
)
from app.threat_intelligence.schemas import ThreatExtractionOutput


def _walk_schema(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk_schema(v)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_schema(item)


@pytest.mark.parametrize(
    "model_cls",
    [
        FinalDecisionOutput,
        ContentInvestigatorOutput,
        RecruiterInvestigatorOutput,
        ThreatIntelligenceOutput,
        ThreatExtractionOutput,
    ],
)
def test_sanitize_gemini_schema_removes_unsupported_keywords_and_empty_objects(model_cls):
    sanitized = sanitize_gemini_schema(model_cls.model_json_schema())

    for node in _walk_schema(sanitized):
        assert "additionalProperties" not in node
        assert "$defs" not in node
        assert "$ref" not in node
        assert "$schema" not in node
        assert "const" not in node
        assert "default" not in node
        if node.get("type") == "object":
            assert node.get("properties"), f"Empty object properties in {model_cls.__name__}: {node}"

    # Verify google.genai SDK accepts the sanitized schema directly
    cfg = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=sanitized,
    )
    assert cfg.response_schema is not None


def test_normalize_list_field_behavior():
    assert normalize_list_field(None) == []
    assert normalize_list_field("None") == []
    assert normalize_list_field(" none ") == []
    assert normalize_list_field("null") == []
    assert normalize_list_field("") == []
    assert normalize_list_field(["a"]) == ["a"]

    with pytest.raises(ValueError, match="Expected list"):
        normalize_list_field("No contradictions were found in text")

    with pytest.raises(ValueError, match="Expected list"):
        normalize_list_field(123)


def test_final_decision_output_normalizes_string_none_contradictions():
    out = FinalDecisionOutput.model_validate(
        {
            "verdict": "HIGH_RISK",
            "riskScore": 85.0,
            "confidence": 0.9,
            "why": ["Requests upfront registration fee"],
            "evidence": [{"source": "content", "claim": "Fee requested"}],
            "contradictions": "None",
            "recommendations": "null",
        }
    )
    assert out.contradictions == []
    assert out.recommendations == []

    with pytest.raises(ValidationError):
        FinalDecisionOutput.model_validate(
            {
                "verdict": "SAFE",
                "riskScore": 10.0,
                "confidence": 0.9,
                "contradictions": "Free-form non-list sentence",
            }
        )


@pytest.mark.asyncio
async def test_gemini_provider_sends_sanitized_schema_and_parses_final_decision():
    provider = GeminiProvider(model="gemini-2.5-flash")
    mock_generate = AsyncMock(
        return_value=SimpleNamespace(
            text=json.dumps(
                {
                    "verdict": "CRITICAL",
                    "riskScore": 92,
                    "confidence": 0.95,
                    "why": ["Requests crypto registration fee"],
                    "evidence": [{"source": "content_investigator", "claim": "Fee requested"}],
                    "contradictions": "None",
                    "recommendations": ["Do not send funds"],
                }
            ),
            usage_metadata=SimpleNamespace(
                prompt_token_count=100,
                candidates_token_count=50,
                total_token_count=150,
            ),
        )
    )
    provider.client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=mock_generate))
    )

    req = LLMRequest(
        task=LLMTask.FINAL_SYNTHESIS,
        prompt="Analyze job",
        system_prompt="System",
        response_model=FinalDecisionOutput,
    )
    resp = await provider.generate(req)

    assert isinstance(resp.parsed_output, FinalDecisionOutput)
    assert resp.parsed_output.verdict == "CRITICAL"
    assert resp.parsed_output.contradictions == []

    sent_config = mock_generate.call_args.kwargs["config"]
    for node in _walk_schema(sent_config.response_schema):
        assert "additionalProperties" not in node


@pytest.mark.asyncio
async def test_groq_provider_handles_none_contradictions_and_fenced_json():
    provider = GroqProvider()
    payload = """```json
    {
      "verdict": "SAFE",
      "riskScore": 12.5,
      "confidence": 0.88,
      "why": ["Verified corporate domain and interview process"],
      "evidence": [{"source": "recruiter_investigator", "claim": "Corporate domain matches"}],
      "contradictions": "None",
      "recommendations": ["Verify offer letter domain"]
    }
    ```"""
    mock_create = AsyncMock(
        return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=payload))],
            usage=SimpleNamespace(prompt_tokens=80, completion_tokens=40, total_tokens=120),
        )
    )
    provider.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create))
    )

    req = LLMRequest(
        task=LLMTask.FINAL_SYNTHESIS,
        prompt="Analyze job",
        system_prompt="System",
        response_model=FinalDecisionOutput,
    )
    resp = await provider.generate(req)
    assert isinstance(resp.parsed_output, FinalDecisionOutput)
    assert resp.parsed_output.contradictions == []
    assert resp.parsed_output.verdict == "SAFE"

    # Non-list arbitrary string still triggers ProviderOutputParsingError
    with pytest.raises(ProviderOutputParsingError):
        parse_structured_output(
            json.dumps(
                {
                    "verdict": "SAFE",
                    "riskScore": 10,
                    "confidence": 0.9,
                    "contradictions": "Arbitrary string instead of list",
                }
            ),
            FinalDecisionOutput,
            "Groq",
        )
