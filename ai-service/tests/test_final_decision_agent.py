import os
import sys
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.agents.final_decision_agent import run_final_decision_agent
from app.evaluation import decision_policy
from app.evaluation.models import BetterEvaluation, EvaluationDimension, EvidenceQuality
from app.orchestrator.investigation_orchestrator import orchestrate_investigation
from app.schemas.agent_contracts import (
    AgentFailure,
    ContentInvestigatorOutput,
    ContradictionDetail,
    EvidenceBundle,
    FinalDecisionOutput,
    InvestigationInput,
    InvestigationState,
    LLMExecutionResult,
    RecruiterInvestigatorOutput,
    Signal,
    ThreatMatch,
)
from app.schemas.investigation_trace import InvestigationTrace


def _bundle_with_four_signals() -> EvidenceBundle:
    return EvidenceBundle(
        contentEvidence=[
            Signal(signal="upfront_payment", severity="high", confidence=0.95, evidence="Must pay $75 registration fee via Bitcoin"),
            Signal(signal="urgency", severity="medium", confidence=0.80, evidence="URGENT HIRING"),
            Signal(signal="no_experience_high_pay", severity="medium", confidence=0.70, evidence="Earn $3,500 weekly with no experience"),
        ],
        recruiterEvidence=[
            Signal(signal="free_email_provider", severity="high", confidence=0.95, evidence="Uses gmail.com for corporate role"),
        ],
        threatEvidence=[],
        supportingSignals=4,
        contradictions=0,
        contradictionDetails=[],
        missingEvidence=[],
        overallEvidenceConfidence=0.75,
        investigationMetadata={},
    )


@pytest.mark.asyncio
async def test_final_decision_constructs_evidence_and_recommendations_when_llm_returns_empty():
    llm_output = FinalDecisionOutput(
        verdict="CRITICAL",
        riskScore=95.0,
        confidence=0.92,
        why=["Demands upfront Bitcoin registration fee and uses free Gmail recruiter email."],
        evidence=[],
        contradictions=[],
        recommendations=[],
    )
    mock_res = LLMExecutionResult(status="COMPLETE", output=llm_output)

    with patch("app.agents.final_decision_agent.call_llm_json", new=AsyncMock(return_value=mock_res)):
        res = await run_final_decision_agent(
            InvestigationInput(jobText="Pay $75 registration fee via Bitcoin"),
            _bundle_with_four_signals(),
        )

    assert res.status == "COMPLETE"
    assert res.degradationReason is None
    assert len(res.output.evidence) == 4
    sources = {e["source"] for e in res.output.evidence}
    assert "content_investigator" in sources
    assert "recruiter_investigator" in sources
    assert len(res.output.recommendations) >= 2
    assert any("upfront" in r.lower() or "fee" in r.lower() for r in res.output.recommendations)


@pytest.mark.asyncio
async def test_final_decision_never_fabricates_evidence_when_bundle_is_empty():
    empty_bundle = EvidenceBundle(
        contentEvidence=[],
        recruiterEvidence=[],
        threatEvidence=[],
        supportingSignals=0,
        contradictions=0,
        contradictionDetails=[],
        missingEvidence=[],
        overallEvidenceConfidence=0.85,
        investigationMetadata={},
    )
    llm_output = FinalDecisionOutput(
        verdict="SAFE",
        riskScore=10.0,
        confidence=0.9,
        why=["Standard engineering posting with no scam signals detected."],
        evidence=[{"source": "invented_source", "claim": "Fabricated claim not in bundle"}],
        contradictions=[],
        recommendations=[],
    )
    mock_res = LLMExecutionResult(status="COMPLETE", output=llm_output)

    with patch("app.agents.final_decision_agent.call_llm_json", new=AsyncMock(return_value=mock_res)):
        res = await run_final_decision_agent(
            InvestigationInput(jobText="Senior Backend Engineer at Verified Corp"),
            empty_bundle,
        )

    assert res.status == "COMPLETE"
    assert res.output.evidence == []
    assert len(res.output.recommendations) >= 1


@pytest.mark.asyncio
async def test_final_decision_handles_valid_evidence_and_whitespace_recommendations():
    bundle = EvidenceBundle(
        contentEvidence=[],
        recruiterEvidence=[],
        threatEvidence=[
            ThreatMatch(
                sourceId="ftc_warning_01",
                similarity=0.89,
                evidenceQuality="primary",
                relevance="high",
                agentConfidence=0.92,
                evidence="Matches FTC advance-fee check scam pattern",
            )
        ],
        supportingSignals=1,
        contradictions=0,
        contradictionDetails=[],
        missingEvidence=[],
        overallEvidenceConfidence=0.9,
        investigationMetadata={},
    )
    llm_output = FinalDecisionOutput(
        verdict="HIGH_RISK",
        riskScore=88.0,
        confidence=0.91,
        why=["Matches FTC advance-fee scam intelligence."],
        evidence=[{"source": "threat_intelligence:ftc_warning_01", "claim": "Matches FTC advance-fee check scam pattern"}],
        contradictions=[],
        recommendations=["   ", ""],  # Malformed/blank recommendation entries
    )
    mock_res = LLMExecutionResult(status="COMPLETE", output=llm_output)

    with patch("app.agents.final_decision_agent.call_llm_json", new=AsyncMock(return_value=mock_res)):
        res = await run_final_decision_agent(InvestigationInput(jobText="Check deposit job"), bundle)

    assert res.status == "COMPLETE"
    assert len(res.output.evidence) == 1
    assert len(res.output.recommendations) >= 1
    assert all(r.strip() for r in res.output.recommendations)


@pytest.mark.asyncio
async def test_final_decision_contradictory_output_demotes_to_partial_and_forces_human_review():
    bundle = _bundle_with_four_signals()
    bundle.contradictions = 1
    bundle.contradictionDetails = [
        ContradictionDetail(
            description="Scam indicators in content are strong, but recruiter identity appears legitimate.",
            agents=["content_investigator", "recruiter_investigator"],
        )
    ]

    # Contradictory LLM output: SAFE verdict paired with riskScore=90.0 and empty contradictions
    llm_output = FinalDecisionOutput(
        verdict="SAFE",
        riskScore=90.0,
        confidence=0.85,
        why=["Mixed signals found in posting."],
        evidence=[],
        contradictions=[],
        recommendations=["Proceed with caution"],
    )
    mock_res = LLMExecutionResult(status="COMPLETE", output=llm_output)

    with patch("app.agents.final_decision_agent.call_llm_json", new=AsyncMock(return_value=mock_res)):
        res = await run_final_decision_agent(InvestigationInput(jobText="Contradictory case"), bundle)

    assert res.status == "PARTIAL"
    assert res.degradationReason == "contradictory_agent_output"
    assert res.output.contradictions == [
        "Scam indicators in content are strong, but recruiter identity appears legitimate."
    ]

    # Verify conservative policy behavior preserves HUMAN_REVIEW (never SAFE or SCAM)
    trace = InvestigationTrace(
        investigationId="contradictory-test",
        state=InvestigationState.PARTIAL,
        input=InvestigationInput(jobText="Contradictory case"),
        agentTraces=[],
        evidenceAggregation=bundle,
        finalDecision=res.output,
        createdAt="2026-01-01T00:00:00Z",
        degradationReason=res.degradationReason,
        evaluation=BetterEvaluation(
            content_risk=EvaluationDimension(score=90.0, label="Very High"),
            recruiter_trust=EvaluationDimension(score=85.0, label="Very High"),
            threat_match=EvaluationDimension(score=0.0, label="Low"),
            historical_similarity=EvaluationDimension(score=0.0, label="Low"),
            overall_risk=EvaluationDimension(score=45.0, label="Medium"),
            evidence_quality=EvidenceQuality(level="High", score=80.0),
            confidence=85.0,
            sources_used=0,
            contradictions=1,
            missing_evidence=0,
        ),
    )
    policy = decision_policy.evaluate(trace)
    assert policy.decision == "HUMAN_REVIEW"
    assert policy.decision not in {"SAFE", "SCAM"}


@pytest.mark.asyncio
async def test_orchestrator_all_agents_complete_with_llm_empty_evidence_reaches_completed():
    content_res = LLMExecutionResult(
        output=ContentInvestigatorOutput(
            riskSignals=[Signal(signal="upfront_payment", severity="high", confidence=0.95, evidence="Pay $75 registration fee")],
            riskScore=85.0,
            confidence=0.92,
        ),
        status="COMPLETE",
        providerAttempts=[],
    )
    recruiter_res = LLMExecutionResult(
        output=RecruiterInvestigatorOutput(
            identitySignals=[Signal(signal="free_email_provider", severity="high", confidence=0.9, evidence="Uses gmail.com")],
            consistencyScore=20.0,
            status="success",
        ),
        status="COMPLETE",
        providerAttempts=[],
    )
    from app.schemas.agent_contracts import ThreatIntelligenceOutput
    threat_res = LLMExecutionResult(
        output=ThreatIntelligenceOutput(
            matches=[
                ThreatMatch(
                    sourceId="ftc_01",
                    similarity=0.91,
                    evidenceQuality="primary",
                    relevance="high",
                    agentConfidence=0.94,
                    evidence="Advance fee fraud match",
                )
            ],
            confidence=0.94,
            status="success",
        ),
        status="COMPLETE",
        providerAttempts=[],
    )
    final_llm_res = LLMExecutionResult(
        output=FinalDecisionOutput(
            verdict="CRITICAL",
            riskScore=95.0,
            confidence=0.93,
            why=["Upfront fee + free email + FTC match."],
            evidence=[],
            contradictions=[],
            recommendations=[],
        ),
        status="COMPLETE",
        providerAttempts=[],
    )

    with patch("app.orchestrator.investigation_orchestrator.run_content_investigator", new=AsyncMock(return_value=content_res)), \
         patch("app.orchestrator.investigation_orchestrator.run_recruiter_investigator", new=AsyncMock(return_value=recruiter_res)), \
         patch("app.orchestrator.investigation_orchestrator.run_threat_intelligence_agent", new=AsyncMock(return_value=threat_res)), \
         patch("services.llm_service.call_llm_json", new=AsyncMock(return_value=final_llm_res)), \
         patch("app.agents.final_decision_agent.call_llm_json", new=AsyncMock(return_value=final_llm_res)):
        trace = await orchestrate_investigation(
            InvestigationInput(jobText="Pay $75 fee", recruiterName="Jane", email="hr@gmail.com")
        )

    assert trace.state == InvestigationState.COMPLETED
    assert len(trace.finalDecision.evidence) == 3
    assert len(trace.finalDecision.recommendations) >= 1
    assert trace.decisionPolicy is not None
    assert trace.decisionPolicy.decision == "SCAM"
