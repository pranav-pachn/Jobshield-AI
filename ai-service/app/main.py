import importlib.util
import os
import logging
from typing import Any, Dict, List, Tuple
from dotenv import load_dotenv
from fastapi import FastAPI, status

load_dotenv()
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

from app.utils.memory_monitor import log_memory
log_memory("application_start")

from app.api.routes import router
from services.scam_detection import initialize_models, get_model_status
from app.llm.telemetry.recorder import (
    start_telemetry_worker,
    stop_telemetry_worker,
    shutdown_telemetry_worker
)

app = FastAPI(
    title="JobShield AI Service",
    description="Multi-model scam detection, RAG embeddings, and LLM telemetry service.",
    version="0.2.0"
)

app.state.startup_completed = False
app.state.startup_error = None

# CORS configuration
BACKEND_ORIGIN = os.environ.get("BACKEND_ORIGIN", "http://localhost:5000")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        BACKEND_ORIGIN,
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:4000",
        "http://127.0.0.1:4000",
        "http://localhost:5000",
        "http://127.0.0.1:5000"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api")
log_memory("services_initialized")


def evaluate_readiness() -> Tuple[int, Dict[str, Any]]:
    """Compute readiness vs. degraded state across startup, models, and runtime dependencies."""
    model_status = get_model_status()
    status_map = model_status.get("status", {})
    models_loaded = model_status.get("models_loaded", {})

    use_real_ai = os.getenv("USE_REAL_AI", "false").strip().lower() == "true"
    embedding_provider = os.getenv("EMBEDDING_PROVIDER", "huggingface").strip().lower()

    startup_error = getattr(app.state, "startup_error", None)
    startup_completed = bool(getattr(app.state, "startup_completed", False))
    all_not_loaded = bool(status_map) and all(v == "not_loaded" for v in status_map.values())
    startup_ok = (startup_error is None) and (startup_completed or not all_not_loaded)

    failed_models = [name for name, state in status_map.items() if state == "failed"]
    has_classifier = status_map.get("fine_tuned") == "loaded" or status_map.get("zero_shot") == "loaded"
    has_semantic = bool(models_loaded.get("semantic"))

    if use_real_ai:
        models_ready = (len(failed_models) == 0) and (has_classifier or has_semantic)
    else:
        models_ready = len(failed_models) == 0

    if embedding_provider == "huggingface":
        embeddings_ready = bool(
            (os.getenv("HF_TOKEN") or os.getenv("HF_API_KEY") or os.getenv("HF_API_TOKEN") or "").strip()
        )
    elif embedding_provider == "local":
        embeddings_ready = (status_map.get("semantic") == "loaded") or (
            importlib.util.find_spec("sentence_transformers") is not None
        )
    else:
        embeddings_ready = False

    llm_ready = any(
        bool((os.getenv(key) or "").strip())
        for key in ("GEMINI_API_KEY", "GROQ_API_KEY", "CEREBRAS_API_KEY", "NVIDIA_API_KEY", "OPENROUTER_API_KEY")
    )
    vector_db_configured = bool((os.getenv("MONGODB_URI") or "").strip())

    blocking_reasons: List[str] = []
    if startup_error:
        blocking_reasons.append("startup_initialization_error")
    elif not startup_ok:
        blocking_reasons.append("startup_not_completed")

    if failed_models:
        blocking_reasons.append(f"model_initialization_failed:{','.join(failed_models)}")
    elif use_real_ai and not models_ready:
        blocking_reasons.append("required_ai_models_unavailable")

    if not embeddings_ready:
        blocking_reasons.append(f"embeddings_unavailable:{embedding_provider}")
    if not llm_ready:
        blocking_reasons.append("llm_provider_keys_missing")

    degraded_reasons: List[str] = list(blocking_reasons)
    if use_real_ai and models_ready and not has_classifier:
        degraded_reasons.append("classifier_fallback_to_heuristics")
    if not vector_db_configured:
        degraded_reasons.append("vector_db_not_configured")

    if blocking_reasons:
        is_degraded = startup_ok
        readiness_status = "degraded" if (startup_ok and not startup_error) else "not_ready"
        http_code = status.HTTP_503_SERVICE_UNAVAILABLE
        ready = False
        degraded = True if is_degraded or bool(failed_models) or bool(startup_error) else False
    elif degraded_reasons:
        readiness_status = "degraded"
        http_code = status.HTTP_200_OK
        ready = True
        degraded = True
    else:
        readiness_status = "ready"
        http_code = status.HTTP_200_OK
        ready = True
        degraded = False

    payload: Dict[str, Any] = {
        "status": readiness_status,
        "ready": ready,
        "degraded": degraded,
        "service": "JobShield AI Service",
        "mode": "real_ai" if use_real_ai else "heuristic_gateway",
        "checks": {
            "startup": startup_ok,
            "models": models_ready,
            "embeddings": embeddings_ready,
            "llm_gateway": llm_ready,
            "vector_db": vector_db_configured,
        },
        "models": model_status,
    }
    if startup_error:
        payload["startup_error"] = startup_error
    if degraded_reasons:
        payload["reasons"] = degraded_reasons

    return http_code, payload


@app.on_event("startup")
async def startup_event():
    """Initialize lightweight resources and non-blocking background workers."""
    logger.info("Starting JobShield AI Service...")
    app.state.startup_completed = False
    app.state.startup_error = None
    start_telemetry_worker()
    try:
        model_status = initialize_models()
        logger.info(f"Model initialization status: {model_status}")
        log_memory("models_initialized")
    except Exception as e:
        logger.error(f"Failed to initialize models during startup: {e}")
        logger.warning("System will continue with rule-based and LLM gateway detection")
        app.state.startup_error = str(e)
    finally:
        app.state.startup_completed = True


@app.on_event("shutdown")
async def shutdown_event():
    """Clean shutdown of background workers and network sessions."""
    logger.info("Shutting down JobShield AI Service...")
    await shutdown_telemetry_worker()


@app.api_route("/", methods=["GET", "HEAD"])
async def root():
    return {
        "status": "running",
        "service": "JobShield AI Service",
        "version": "0.2.0"
    }


@app.get("/health/live")
async def liveness_probe():
    """Fast liveness probe for orchestrators (e.g. Kubernetes, Render)."""
    return {
        "status": "alive",
        "service": "JobShield AI Service"
    }


@app.get("/health/ready")
async def readiness_probe():
    """Readiness probe that distinguishes full readiness, degraded operation, and non-ready states."""
    http_code, payload = evaluate_readiness()
    return JSONResponse(status_code=http_code, content=payload)


@app.get("/health")
async def health_check():
    """Backwards-compatible health check endpoint."""
    _, readiness = evaluate_readiness()
    return {
        "status": "ok" if not readiness["degraded"] and readiness["ready"] else readiness["status"],
        "ready": readiness["ready"],
        "degraded": readiness["degraded"],
        "models": readiness["models"],
        "service": "JobShield AI Service"
    }


@app.get("/models")
async def model_status():
    """Detailed model status endpoint."""
    return get_model_status()


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("AI_SERVICE_PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
