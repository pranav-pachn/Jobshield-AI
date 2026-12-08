import math
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app.main as main_module
from app.orchestrator.investigation_orchestrator import orchestrate_investigation
from app.schemas.agent_contracts import (
    AgentFailure,
    ContentInvestigatorOutput,
    FinalDecisionOutput,
    InvestigationInput,
    InvestigationState,
    LLMExecutionResult,
    RecruiterInvestigatorOutput,
)
from services.rag_retrieval import (
    EmbeddingProviderUnavailableError,
    clear_embedding_cache,
    embed_query,
)


def _dummy_vec(seed: float = 0.05) -> list[float]:
    vec = [float((i % 13 + 1) * seed) for i in range(384)]
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec]


@pytest.fixture(autouse=True)
def _clean_env_and_cache(monkeypatch):
    clear_embedding_cache()
    monkeypatch.setenv("EMBEDDING_PROVIDER", "huggingface")
    monkeypatch.setenv("HF_TOKEN", "hf_secret_token_should_never_leak")
    monkeypatch.setenv("EMBEDDING_ALLOW_LOCAL_FALLBACK", "false")
    monkeypatch.delenv("SECONDARY_EMBEDDING_URL", raising=False)
    monkeypatch.delenv("EMBEDDING_SECONDARY_URL", raising=False)
    monkeypatch.delenv("SECONDARY_EMBEDDING_MODEL", raising=False)
    yield
    clear_embedding_cache()


def test_primary_200_normal_rag_retrieval():
    mock_200 = MagicMock()
    mock_200.status_code = 200
    mock_200.json.return_value = _dummy_vec()

    with patch.object(httpx.Client, "post", return_value=mock_200) as mock_post:
        vec = embed_query("software engineer remote job")

    assert len(vec) == 384
    assert mock_post.call_count == 1


def test_primary_402_falls_back_to_compatible_secondary(monkeypatch):
    monkeypatch.setenv("SECONDARY_EMBEDDING_URL", "https://secondary-minilm.example.internal/embed")
    monkeypatch.setenv("SECONDARY_EMBEDDING_TOKEN", "sec_token_123")

    mock_402 = MagicMock()
    mock_402.status_code = 402
    mock_402.text = "Purchase pre-paid credits"

    mock_200 = MagicMock()
    mock_200.status_code = 200
    mock_200.json.return_value = {"embedding": _dummy_vec(0.07)}

    with patch.object(httpx.Client, "post", side_effect=[mock_402, mock_200]) as mock_post:
        vec = embed_query("pay registration fee for interview")

    assert len(vec) == 384
    assert mock_post.call_count == 2  # Fast-failed on 402 primary, then 1 call to secondary


def test_primary_429_exhausts_bounded_retries_and_uses_secondary(monkeypatch):
    monkeypatch.setenv("SECONDARY_EMBEDDING_URL", "https://secondary-minilm.example.internal/embed")
    monkeypatch.setenv("HF_EMBEDDING_MAX_RETRIES", "2")

    mock_429 = MagicMock()
    mock_429.status_code = 429
    mock_429.text = "Rate limit exceeded"
    mock_429.headers = {}
    mock_429.json.return_value = {"error": "Rate limit exceeded"}

    mock_200 = MagicMock()
    mock_200.status_code = 200
    mock_200.json.return_value = _dummy_vec(0.09)

    with patch.object(httpx.Client, "post", side_effect=[mock_429, mock_429, mock_200]) as mock_post:
        with patch("time.sleep", return_value=None):
            vec = embed_query("telegram recruiter crypto job")

    assert len(vec) == 384
    assert mock_post.call_count == 3


def test_both_primary_and_secondary_fail_raises_explicit_unavailable(monkeypatch):
    monkeypatch.setenv("SECONDARY_EMBEDDING_URL", "https://secondary-minilm.example.internal/embed")
    monkeypatch.setenv("SECONDARY_EMBEDDING_MAX_RETRIES", "1")

    mock_402 = MagicMock()
    mock_402.status_code = 402
    mock_402.text = "Purchase pre-paid credits"

    req = httpx.Request("POST", "https://secondary-minilm.example.internal/embed")
    timeout_err = httpx.ReadTimeout("Secondary timed out", request=req)

    with patch.object(httpx.Client, "post", side_effect=[mock_402, timeout_err]):
        with pytest.raises(EmbeddingProviderUnavailableError) as exc_info:
            embed_query("work from home data entry")

    assert exc_info.value.reason == "EMBEDDING_PROVIDER_UNAVAILABLE"
    assert exc_info.value.status_code == 503


def test_incompatible_secondary_model_rejected(monkeypatch):
    monkeypatch.setenv("SECONDARY_EMBEDDING_URL", "https://secondary.example/embed")
    monkeypatch.setenv("SECONDARY_EMBEDDING_MODEL", "text-embedding-3-small")

    mock_402 = MagicMock()
    mock_402.status_code = 402
    mock_402.text = "Purchase pre-paid credits"

    with patch.object(httpx.Client, "post", return_value=mock_402):
        with pytest.raises(ValueError, match="Incompatible secondary embedding model"):
            embed_query("senior backend role")


@pytest.mark.asyncio
async def test_threat_agent_failure_marks_investigation_degraded_and_forces_human_review():
    content_res = LLMExecutionResult(
        output=ContentInvestigatorOutput(riskSignals=[], riskScore=15.0, confidence=0.9),
        status="COMPLETE",
        providerAttempts=[],
    )
    recruiter_res = LLMExecutionResult(
        output=RecruiterInvestigatorOutput(identitySignals=[], consistencyScore=85.0, status="success"),
        status="COMPLETE",
        providerAttempts=[],
    )
    final_res = LLMExecutionResult(
        output=FinalDecisionOutput(
            verdict="LOW_RISK",
            riskScore=15.0,
            confidence=0.9,
            why=["Low heuristic risk, threat intel unavailable"],
            evidence=[{"source": "content_investigator", "claim": "No fee detected"}],
            contradictions=[],
            recommendations=["Verify offer independently"],
        ),
        status="COMPLETE",
        providerAttempts=[],
    )

    with patch(
        "app.orchestrator.investigation_orchestrator.run_content_investigator",
        new=AsyncMock(return_value=content_res),
    ), patch(
        "app.orchestrator.investigation_orchestrator.run_recruiter_investigator",
        new=AsyncMock(return_value=recruiter_res),
    ), patch(
        "app.orchestrator.investigation_orchestrator.run_threat_intelligence_agent",
        new=AsyncMock(
            side_effect=EmbeddingProviderUnavailableError(
                "Hugging Face inference billing/credits required (HTTP 402)"
            )
        ),
    ), patch(
        "app.orchestrator.investigation_orchestrator.run_final_decision_agent",
        new=AsyncMock(return_value=final_res),
    ):
        trace = await orchestrate_investigation(
            InvestigationInput(jobText="Software engineer position with standard interview process.")
        )

    assert isinstance(trace.threatFindings, AgentFailure)
    assert trace.state == InvestigationState.DEGRADED
    assert trace.decisionPolicy is not None
    assert trace.decisionPolicy.decision == "HUMAN_REVIEW"
    assert trace.decisionPolicy.decision not in {"SAFE", "SCAM"}


@pytest.mark.parametrize(
    "endpoint,body",
    [
        ("/api/threat-intelligence/search", {"query": "registration fee"}),
        ("/api/embed", {"text": "registration fee"}),
        ("/api/knowledge/duplicate-check", {"text": "registration fee"}),
        ("/api/knowledge/conflict-check", {"text": "registration fee"}),
    ],
)
def test_standalone_rag_endpoints_return_503_without_leaking_secrets(endpoint, body):
    secret_marker = "hf_secret_token_should_never_leak"
    raw_upstream_err = f"Upstream error using token {secret_marker}"

    with patch("app.main.initialize_models", return_value={"fine_tuned": "skipped", "zero_shot": "skipped", "semantic": "skipped"}), \
         patch("app.main.start_telemetry_worker"), \
         patch("app.main.shutdown_telemetry_worker"), \
         patch(
             "app.api.routes.embed_query",
             side_effect=EmbeddingProviderUnavailableError(raw_upstream_err),
         ):
        with TestClient(main_module.app) as client:
            res = client.post(endpoint, json=body)

    assert res.status_code == 503
    data = res.json()
    assert data["status"] == "unavailable"
    assert data["reason"] == "EMBEDDING_PROVIDER_UNAVAILABLE"
    assert secret_marker not in res.text
    assert raw_upstream_err not in res.text
