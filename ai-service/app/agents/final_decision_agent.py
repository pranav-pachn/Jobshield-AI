import logging
from typing import Any, Dict, List, Set, Tuple
from app.schemas.agent_contracts import (
    InvestigationInput,
    EvidenceBundle,
    FinalDecisionOutput,
    LLMExecutionResult
)
from services.llm_service import call_llm_json, AGENT_FINAL
from app.orchestrator.budget import BudgetController

logger = logging.getLogger(__name__)


def _build_bundle_evidence_items(evidence_bundle: EvidenceBundle) -> List[Dict[str, Any]]:
    """Construct traceable evidence items strictly from aggregated upstream agent outputs."""
    items: List[Dict[str, Any]] = []

    for sig in evidence_bundle.contentEvidence:
        items.append({
            "source": "content_investigator",
            "signal": sig.signal,
            "severity": sig.severity,
            "claim": f"[{sig.severity}] {sig.signal}: {sig.evidence}",
        })

    for sig in evidence_bundle.recruiterEvidence:
        items.append({
            "source": "recruiter_investigator",
            "signal": sig.signal,
            "severity": sig.severity,
            "claim": f"[{sig.severity}] {sig.signal}: {sig.evidence}",
        })

    for match in evidence_bundle.threatEvidence:
        items.append({
            "source": f"threat_intelligence:{match.sourceId}",
            "relevance": match.relevance,
            "similarity": match.similarity,
            "claim": match.evidence,
        })

    return items


def _normalize_and_merge_evidence(
    llm_evidence: List[Dict[str, Any]],
    evidence_bundle: EvidenceBundle,
) -> List[Dict[str, Any]]:
    """
    Ensure every EvidenceBundle signal/match is preserved in final evidence.
    Never fabricates evidence when the bundle itself is empty; only keeps LLM items
    whose source/claim can be traced back to an actual bundle source or signal.
    """
    bundle_items = _build_bundle_evidence_items(evidence_bundle)
    if not bundle_items:
        return []

    allowed_sources: Set[str] = {item["source"].lower() for item in bundle_items}
    allowed_tokens: Set[str] = set()
    for item in bundle_items:
        if "signal" in item and item["signal"]:
            allowed_tokens.add(str(item["signal"]).lower())
        allowed_tokens.add(str(item["claim"]).lower())

    merged: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str]] = set()

    for item in bundle_items:
        key = (item["source"].strip().lower(), item["claim"].strip().lower())
        if key not in seen:
            seen.add(key)
            merged.append(item)

    for raw in llm_evidence or []:
        if not isinstance(raw, dict):
            continue
        source = str(raw.get("source") or "").strip()
        claim = str(raw.get("claim") or "").strip()
        if not source or not claim:
            continue

        source_lower = source.lower()
        claim_lower = claim.lower()
        is_grounded = (
            source_lower in allowed_sources
            or any(src in source_lower or source_lower in src for src in allowed_sources)
            or any(tok in claim_lower for tok in allowed_tokens if len(tok) >= 4)
        )
        if not is_grounded:
            continue

        key = (source_lower, claim_lower)
        if key not in seen:
            seen.add(key)
            merged.append({"source": source, "claim": claim})

    return merged


def _build_deterministic_recommendations(
    out: FinalDecisionOutput,
    evidence_bundle: EvidenceBundle,
) -> List[str]:
    """Generate actionable, signal-grounded candidate recommendations when LLM recommendations are missing."""
    recs: List[str] = []
    signals_lower = {
        s.signal.lower()
        for s in (*evidence_bundle.contentEvidence, *evidence_bundle.recruiterEvidence)
    }

    if any("payment" in s or "fee" in s or "crypto" in s for s in signals_lower):
        recs.append("Do not pay any upfront registration, training, or equipment fees, especially via cryptocurrency or wire transfer.")

    if any("email" in s or "domain" in s or "recruiter" in s for s in signals_lower):
        recs.append("Verify the recruiter's identity independently through the company's official domain and careers portal before sharing personal data.")

    if any("telegram" in s or "whatsapp" in s or "urgency" in s for s in signals_lower):
        recs.append("Avoid moving interviews or onboarding to encrypted messaging apps under artificial urgency.")

    if evidence_bundle.contradictions > 0:
        recs.append("Review the conflicting signals between job content and recruiter identity carefully before proceeding.")

    if evidence_bundle.missingEvidence:
        recs.append("Automated threat checks were incomplete; perform manual company verification before applying or sharing documents.")

    if not recs:
        if out.verdict in ("HIGH_RISK", "CRITICAL") or out.riskScore >= 70:
            recs.append("Treat this posting as high risk: do not share sensitive personal, banking, or government ID information.")
        elif out.verdict == "MEDIUM_RISK" or out.riskScore >= 35:
            recs.append("Verify the hiring company's official website and confirm the job listing exists there before proceeding.")
        else:
            recs.append("Proceed with standard hiring precautions and verify the offer directly via official company channels.")

    return recs


def _clean_recommendations(raw_recs: Any) -> List[str]:
    if not isinstance(raw_recs, list):
        return []
    cleaned: List[str] = []
    for item in raw_recs:
        if isinstance(item, str) and item.strip():
            cleaned.append(item.strip())
    return cleaned


def _has_contradictory_output(out: FinalDecisionOutput) -> bool:
    """Detect internal contradictions between LLM verdict and riskScore."""
    if out.verdict == "SAFE" and out.riskScore >= 70.0:
        return True
    if out.verdict in ("HIGH_RISK", "CRITICAL") and out.riskScore <= 20.0:
        return True
    return False


async def run_final_decision_agent(
    input_data: InvestigationInput,
    evidence_bundle: EvidenceBundle,
    max_tokens: int = 1500,
    investigation_id: str = None,
    budget: BudgetController = None
) -> LLMExecutionResult[FinalDecisionOutput]:
    """
    Agent 5 — Final Decision Agent
    Synthesizes the aggregated EvidenceBundle and original inputs to produce the final auditable decision.
    EvidenceBundle owns factual evidence; LLM interprets and provides reasoning; deterministic rules
    ground final evidence, contradictions, and recommendations.
    """
    logger.info("Running Final Decision Agent...")
    
    system_prompt = """You are the Final Decision Agent for JobShield.
Your job is to synthesize an aggregated EvidenceBundle and the original job posting into a final fraud assessment.

You MUST NOT independently reinvestigate everything. Your role is synthesis and reasoning over the provided evidence.

Review the evidence, contradictions, and missing information carefully.
Produce an auditable final decision.

Output your analysis strictly in the following JSON format:
{
  "verdict": "SAFE|LOW_RISK|MEDIUM_RISK|HIGH_RISK|CRITICAL",
  "riskScore": float (0 to 100),
  "confidence": float (0.0 to 1.0),
  "why": ["string (human-readable reasoning)"],
  "evidence": [
    {
      "source": "string (agent name or threat source)",
      "claim": "string (what the evidence says)"
    }
  ],
  "contradictions": ["string (how you resolved any contradictions; return [] if none)"],
  "recommendations": ["string (actionable advice for the candidate)"]
}

Strict JSON array rules:
- For "contradictions", "why", "evidence", and "recommendations": always return a JSON array.
- If no contradictions are found, return [].
- Never return "None", "null", or an empty string for any array field.
"""

    user_prompt = f"=== JOB TEXT ===\n{input_data.jobText}\n\n=== EVIDENCE BUNDLE ===\n{evidence_bundle.model_dump_json(indent=2)}"
    
    try:
        response = await call_llm_json(
            system_prompt,
            user_prompt,
            FinalDecisionOutput,
            max_tokens=max_tokens,
            agent_name=AGENT_FINAL,
            investigation_id=investigation_id,
            budget=budget
        )
        
        # 1. Missing output must never be treated as success
        if response.output is None:
            response.status = "FAILED"
            if not response.degradationReason:
                response.degradationReason = "missing_final_decision_output"
            return response

        # 2. A FAILED response must remain FAILED
        if response.status == "FAILED":
            return response

        out = response.output

        # 3. Validate required fields are usable before accepting
        valid_verdicts = {"SAFE", "LOW_RISK", "MEDIUM_RISK", "HIGH_RISK", "CRITICAL"}
        if out.verdict not in valid_verdicts:
            response.status = "FAILED"
            response.degradationReason = f"invalid_verdict_{out.verdict}"
            return response

        if not isinstance(out.riskScore, (int, float)) or out.riskScore < 0.0 or out.riskScore > 100.0:
            response.status = "FAILED"
            response.degradationReason = "invalid_risk_score_bounds"
            return response

        if not isinstance(out.confidence, (int, float)) or out.confidence < 0.0 or out.confidence > 1.0:
            response.status = "FAILED"
            response.degradationReason = "invalid_confidence_bounds"
            return response

        cleaned_why = [w.strip() for w in (out.why or []) if isinstance(w, str) and w.strip()]
        if not cleaned_why:
            response.status = "FAILED"
            response.degradationReason = "missing_decision_explanation"
            return response
        out.why = cleaned_why

        # 4. Ground evidence, contradictions, and recommendations deterministically from EvidenceBundle
        out.evidence = _normalize_and_merge_evidence(out.evidence, evidence_bundle)

        if evidence_bundle.contradictionDetails and not out.contradictions:
            out.contradictions = [c.description for c in evidence_bundle.contradictionDetails]

        cleaned_recs = _clean_recommendations(out.recommendations)
        out.recommendations = cleaned_recs if cleaned_recs else _build_deterministic_recommendations(out, evidence_bundle)

        # 5. Flag contradictory LLM verdict vs. riskScore as PARTIAL so Decision Policy escalates to HUMAN_REVIEW
        if _has_contradictory_output(out) and response.status == "COMPLETE":
            response.status = "PARTIAL"
            response.degradationReason = "contradictory_agent_output"

        return response
    except Exception as e:
        logger.error(f"Final decision agent failed: {e}")
        raise
