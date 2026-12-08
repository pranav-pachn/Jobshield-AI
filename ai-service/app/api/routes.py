import logging
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Dict, Optional

from services.scam_detection import detect_scam_async
from services.rag_retrieval import (
    embed_query,
    retrieve_chunks,
    format_context,
    EmbeddingProviderUnavailableError,
    VectorStoreUnavailableError,
)

logger = logging.getLogger(__name__)
router = APIRouter()

import os
import time
import asyncio
from fastapi import BackgroundTasks, Response, status, Request
from fastapi.responses import JSONResponse, StreamingResponse
from app.schemas.agent_contracts import InvestigationInput
from app.orchestrator.investigation_orchestrator import orchestrate_investigation_stream


def _service_unavailable_response(reason: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={
            "status": "unavailable",
            "reason": reason,
            "message": message,
        },
    )

MAX_ACTIVE = int(os.environ.get("INVESTIGATION_MAX_ACTIVE", 1))
MAX_QUEUED = int(os.environ.get("INVESTIGATION_MAX_QUEUED", 30))

_active_sem = asyncio.Semaphore(MAX_ACTIVE)
_queue_sem = asyncio.Semaphore(MAX_QUEUED)

class InvestigationMetrics:
    active_count = 0
    queued_count = 0
    rejected_count = 0
    total_queue_wait_ms = 0
    total_admitted = 0


class AnalysisRequest(BaseModel):
    text: str

class ThreatSearchRequest(BaseModel):
    query: str
    limit: Optional[int] = 5

class ThreatSearchResponse(BaseModel):
    query: str
    context: str
    chunks: List[Dict]


class HybridIntelligence(BaseModel):
    """STEP 6: Hybrid Intelligence Score Details"""
    method: str  # "hybrid_60_40"
    formula: str  # finalScore = (ruleScore * 0.6) + (aiScore * 0.4)
    rule_based_score: float  # 0-1
    ai_score: float  # 0-1
    rule_weight: float  # 0.6
    ai_weight: float  # 0.4
    rule_contribution: float  # rule_score * weight
    ai_contribution: float  # ai_score * weight
    confidence_level: str  # "HIGH", "MEDIUM", "LOW"
    confidence_score: float  # 0-1
    agreement: str  # "STRONG", "MODERATE", "WEAK"


class AnalysisResponse(BaseModel):
    scam_probability: float
    risk_level: str
    suspicious_phrases: List[str]
    reasons: List[str]
    # STEP 3: Heuristic risk score additions
    heuristic_score: int  # 0-100 scale
    heuristic_flag: str  # "HIGH", "MEDIUM", "LOW"
    ai_models_used: bool  # Transparency: was AI processing used?
    # STEP 4: Conditional AI trigger information
    text_complexity: Optional[float] = None  # Text complexity 0-1
    heuristic_confidence: Optional[float] = None  # Confidence in heuristic 0-1
    ai_decision_reason: Optional[str] = None  # Why AI was/wasn't called
    # STEP 6: Hybrid Intelligence - Merge Results
    hybrid_intelligence: Optional[HybridIntelligence] = None
    # Optional detailed breakdown (for comprehensive analysis)
    component_scores: Optional[Dict] = None
    phrase_details: Optional[Dict] = None
    rag_evidence: Optional[List[Dict]] = None


@router.post("/analyze", response_model=AnalysisResponse)
@router.post("/analyze-job", response_model=AnalysisResponse)
async def analyze_job(request: AnalysisRequest):
    """
    Analyze job posting or recruiter message for scam indicators.
    
    STEP 3 Optimization: Uses heuristic risk scoring to determine if AI processing is needed.
    - If heuristic risk > 40: Classified as HIGH immediately (AI models skipped → cost savings)
    - If heuristic risk > 20: Classified as MEDIUM (AI verification enabled)
    - Otherwise: LOW risk (minimal AI processing)
    
    STEP 6 Enhancement: Hybrid Intelligence merges results with formula:
    finalScore = (ruleScore * 0.6) + (aiScore * 0.4)
    - 60% weight to rule-based detection (explainable, reliable)
    - 40% weight to AI models (sophisticated pattern detection)
    """
    if not request.text or len(request.text.strip()) == 0:
        raise HTTPException(status_code=400, detail="Text cannot be empty")

    result = await detect_scam_async(request.text)

    # STEP 6: Parse hybrid intelligence details if available
    hybrid_intel = None
    if "hybrid_intelligence" in result:
        hi = result["hybrid_intelligence"]
        hybrid_intel = HybridIntelligence(
            method=hi.get("method", "hybrid_60_40"),
            formula=hi.get("formula", "finalScore = (ruleScore * 0.6) + (aiScore * 0.4)"),
            rule_based_score=hi.get("rule_based_score", 0.0),
            ai_score=hi.get("ai_score", 0.0),
            rule_weight=hi.get("rule_weight", 0.6),
            ai_weight=hi.get("ai_weight", 0.4),
            rule_contribution=hi.get("rule_contribution", 0.0),
            ai_contribution=hi.get("ai_contribution", 0.0),
            confidence_level=hi.get("confidence_level", "LOW"),
            confidence_score=hi.get("confidence_score", 0.0),
            agreement=hi.get("agreement", "WEAK"),
        )

    return AnalysisResponse(
        scam_probability=result["scam_probability"],
        risk_level=result["risk_level"],
        suspicious_phrases=result["suspicious_phrases"],
        reasons=result["reasons"],
        heuristic_score=result["heuristic_score"],
        heuristic_flag=result["heuristic_flag"],
        ai_models_used=result["ai_models_used"],
        text_complexity=result.get("text_complexity"),
        heuristic_confidence=result.get("heuristic_confidence"),
        ai_decision_reason=result.get("ai_decision_reason"),
        hybrid_intelligence=hybrid_intel,
        component_scores=result.get("component_scores"),
        phrase_details=result.get("phrase_details"),
        rag_evidence=result.get("rag_evidence"),
    )

@router.post("/threat-intelligence/search", response_model=ThreatSearchResponse)
async def search_threats(request: ThreatSearchRequest):
    """
    Search for relevant threat intelligence using RAG.
    Returns the vector search chunks and a formatted context string.
    """
    if not request.query or len(request.query.strip()) == 0:
        raise HTTPException(status_code=400, detail="Query cannot be empty")
        
    try:
        embedding = embed_query(request.query)
        chunks = retrieve_chunks(embedding, limit=request.limit)
        context = format_context(chunks)
        
        return ThreatSearchResponse(
            query=request.query,
            context=context,
            chunks=chunks
        )
    except EmbeddingProviderUnavailableError as e:
        logger.warning("Threat search unavailable (embedding provider): %s", e.reason)
        return _service_unavailable_response(
            "EMBEDDING_PROVIDER_UNAVAILABLE",
            "Threat intelligence search is temporarily unavailable.",
        )
    except VectorStoreUnavailableError as e:
        logger.warning("Threat search unavailable (vector DB): %s", e.reason)
        return _service_unavailable_response(
            "VECTOR_DB_UNAVAILABLE",
            "Threat intelligence store is temporarily unavailable.",
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("Threat search failed: %s", e)
        raise HTTPException(status_code=500, detail="Internal error during threat intelligence search.")

class EmbedRequest(BaseModel):
    text: str
    model: Optional[str] = "all-MiniLM-L6-v2"

class EmbedResponse(BaseModel):
    embedding: List[float]

@router.post("/embed", response_model=EmbedResponse)
async def get_embedding(request: EmbedRequest):
    """
    Generate an embedding for the provided text.
    Used by the backend to store KnowledgeItems in the Learning Loop.
    """
    if not request.text or len(request.text.strip()) == 0:
        raise HTTPException(status_code=400, detail="Text cannot be empty")
        
    try:
        embedding = embed_query(request.text)
        return EmbedResponse(embedding=embedding)
    except EmbeddingProviderUnavailableError as e:
        logger.warning("Embedding endpoint unavailable: %s", e.reason)
        return _service_unavailable_response(
            "EMBEDDING_PROVIDER_UNAVAILABLE",
            "Embedding service is temporarily unavailable.",
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("Embedding generation failed: %s", e)
        raise HTTPException(status_code=500, detail="Internal error during embedding generation.")

class KnowledgeCheckRequest(BaseModel):
    text: str

class DuplicateCheckResponse(BaseModel):
    isDuplicate: bool
    confidence: float
    duplicates: List[Dict]

@router.post("/knowledge/duplicate-check", response_model=DuplicateCheckResponse)
async def check_duplicate_knowledge(request: KnowledgeCheckRequest):
    """
    Check if the proposed knowledge is a semantic duplicate.
    Uses vector similarity first, and LLM for final semantic adjudication.
    """
    if not request.text or len(request.text.strip()) == 0:
        raise HTTPException(status_code=400, detail="Text cannot be empty")
        
    try:
        # 1. Retrieve candidates using embedding
        embedding = embed_query(request.text)
        # Using higher threshold and limited results for duplicates
        chunks = retrieve_chunks(embedding, limit=3)
        
        duplicates = []
        is_dup = False
        highest_conf = 0.0
        
        for chunk in chunks:
            sim = chunk.get("score", 0.0)
            if sim > 0.88: # High similarity threshold for candidate
                from services.llm_service import call_llm_json, AGENT_EVALUATOR
                
                # 2. LLM semantic adjudication
                prompt = f"""Compare these two threat intelligence statements. Are they expressing the EXACT same underlying fact/intelligence?
                
                Statement A (Existing): "{chunk.get('content', '')}"
                Statement B (New): "{request.text}"
                
                Reply strictly in JSON:
                {{
                  "isDuplicate": true/false,
                  "confidence": 0.0-1.0
                }}
                """
                class DupResult(BaseModel):
                    isDuplicate: bool
                    confidence: float
                    
                llm_res = await call_llm_json("You are a semantic duplicate detector.", prompt, DupResult, max_tokens=100)
                if llm_res.output and llm_res.output.isDuplicate:
                    is_dup = True
                    highest_conf = max(highest_conf, llm_res.output.confidence)
                    duplicates.append({
                        "knowledgeId": chunk.get("documentId", ""),
                        "existingClaim": chunk.get("content", ""),
                        "similarity": sim
                    })
        
        return DuplicateCheckResponse(
            isDuplicate=is_dup,
            confidence=highest_conf,
            duplicates=duplicates
        )
    except EmbeddingProviderUnavailableError as e:
        logger.warning("Duplicate check unavailable (embedding provider): %s", e.reason)
        return _service_unavailable_response(
            "EMBEDDING_PROVIDER_UNAVAILABLE",
            "Duplicate knowledge check is temporarily unavailable.",
        )
    except VectorStoreUnavailableError as e:
        logger.warning("Duplicate check unavailable (vector DB): %s", e.reason)
        return _service_unavailable_response(
            "VECTOR_DB_UNAVAILABLE",
            "Threat intelligence store is temporarily unavailable.",
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Duplicate check failed: {e}")
        raise HTTPException(status_code=500, detail="Duplicate check failed.")

class ConflictCheckResponse(BaseModel):
    hasConflict: bool
    confidence: float
    conflicts: List[Dict]

@router.post("/knowledge/conflict-check", response_model=ConflictCheckResponse)
async def check_conflict_knowledge(request: KnowledgeCheckRequest):
    """
    Check if the proposed knowledge contradicts existing active knowledge.
    Retrieves top candidates, then uses LLM to identify contradictions.
    """
    if not request.text or len(request.text.strip()) == 0:
        raise HTTPException(status_code=400, detail="Text cannot be empty")
        
    try:
        # 1. Retrieve top candidates
        embedding = embed_query(request.text)
        chunks = retrieve_chunks(embedding, limit=5)
        
        conflicts = []
        has_conflict = False
        highest_conf = 0.0
        
        if chunks:
            from services.llm_service import call_llm_json
            
            context_str = "\n".join([f"[{c.get('documentId', 'id')}] {c.get('content', '')}" for c in chunks])
            
            prompt = f"""Does the New Claim directly CONTRADICT any of the Existing Active Knowledge? 
            Contradiction means they cannot both be true simultaneously (e.g. one says safe, the other says scam).
            
            Existing Active Knowledge:
            {context_str}
            
            New Claim: "{request.text}"
            
            Reply strictly in JSON:
            {{
              "hasConflict": true/false,
              "confidence": 0.0-1.0,
              "conflicts": [
                {{
                  "knowledgeId": "id from context",
                  "existingClaim": "exact text from context",
                  "relationship": "CONTRADICTORY"
                }}
              ]
            }}
            """
            
            class ConflictResItem(BaseModel):
                knowledgeId: str
                existingClaim: str
                relationship: str
                
            class ConflictRes(BaseModel):
                hasConflict: bool
                confidence: float
                conflicts: List[ConflictResItem]
                
            llm_res = await call_llm_json("You are a strict logical contradiction detector.", prompt, ConflictRes, max_tokens=300)
            
            if llm_res.output and llm_res.output.hasConflict:
                has_conflict = True
                highest_conf = llm_res.output.confidence
                conflicts = [c.dict() for c in llm_res.output.conflicts]
                
        return ConflictCheckResponse(
            hasConflict=has_conflict,
            confidence=highest_conf,
            conflicts=conflicts
        )
    except EmbeddingProviderUnavailableError as e:
        logger.warning("Conflict check unavailable (embedding provider): %s", e.reason)
        return _service_unavailable_response(
            "EMBEDDING_PROVIDER_UNAVAILABLE",
            "Conflict knowledge check is temporarily unavailable.",
        )
    except VectorStoreUnavailableError as e:
        logger.warning("Conflict check unavailable (vector DB): %s", e.reason)
        return _service_unavailable_response(
            "VECTOR_DB_UNAVAILABLE",
            "Threat intelligence store is temporarily unavailable.",
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Conflict check failed: {e}")
        raise HTTPException(status_code=500, detail="Conflict check failed.")

from app.schemas.agent_contracts import InvestigationInput
from app.schemas.investigation_trace import InvestigationTrace
from app.orchestrator.investigation_orchestrator import orchestrate_investigation

@router.post("/investigate", response_model=InvestigationTrace)
async def investigate_job(request: InvestigationInput, response: Response):
    """
    Phase 2/3: Full multi-agent investigation with B8 Admission Control.
    """
    if not request.jobText or len(request.jobText.strip()) == 0:
        raise HTTPException(status_code=400, detail="jobText cannot be empty")
        
    # B8: Global Admission Control
    if _queue_sem.locked():
        InvestigationMetrics.rejected_count += 1
        raise HTTPException(
            status_code=503, 
            detail="Investigation capacity temporarily reached. Please retry shortly."
        )
        
    async with _queue_sem:
        InvestigationMetrics.queued_count += 1
        queue_start = time.time()
        
        # Wait to become active
        async with _active_sem:
            queue_wait = time.time() - queue_start
            InvestigationMetrics.queued_count -= 1
            InvestigationMetrics.active_count += 1
            InvestigationMetrics.total_queue_wait_ms += int(queue_wait * 1000)
            InvestigationMetrics.total_admitted += 1
            
            try:
                trace = await orchestrate_investigation(request)
            finally:
                InvestigationMetrics.active_count -= 1
                
    return trace

from fastapi.responses import StreamingResponse
from app.orchestrator.investigation_orchestrator import orchestrate_investigation_stream

@router.post("/investigate/stream")
async def investigate_job_stream(request_data: InvestigationInput, request: Request):
    """
    Phase 3C-4: Progressive streaming investigation.
    """
    if not request_data.jobText or len(request_data.jobText.strip()) == 0:
        raise HTTPException(status_code=400, detail="jobText cannot be empty")
        
    # B8: Global Admission Control
    if _queue_sem.locked():
        InvestigationMetrics.rejected_count += 1
        raise HTTPException(
            status_code=503, 
            detail="Investigation capacity temporarily reached. Please retry shortly."
        )
        
    async def event_generator():
        async with _queue_sem:
            InvestigationMetrics.queued_count += 1
            queue_start = time.time()
            
            async with _active_sem:
                queue_wait = time.time() - queue_start
                InvestigationMetrics.queued_count -= 1
                InvestigationMetrics.active_count += 1
                InvestigationMetrics.total_queue_wait_ms += int(queue_wait * 1000)
                InvestigationMetrics.total_admitted += 1
                
                try:
                    async for event in orchestrate_investigation_stream(request_data, request=request):
                        yield event
                finally:
                    InvestigationMetrics.active_count -= 1

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@router.get("/metrics/admission")
async def get_admission_metrics():
    return {
        "max_active": MAX_ACTIVE,
        "max_queued": MAX_QUEUED,
        "active_count": InvestigationMetrics.active_count,
        "queue_depth": InvestigationMetrics.queued_count,
        "rejected_count": InvestigationMetrics.rejected_count,
        "avg_queue_wait_ms": (InvestigationMetrics.total_queue_wait_ms / InvestigationMetrics.total_admitted) if InvestigationMetrics.total_admitted > 0 else 0
    }

