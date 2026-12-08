import os
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app.main as main_module  # noqa: E402


def _set_healthy_env(monkeypatch):
    monkeypatch.setenv("USE_REAL_AI", "false")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "huggingface")
    monkeypatch.setenv("HF_TOKEN", "hf_test_token")
    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
    monkeypatch.setenv("MONGODB_URI", "mongodb+srv://user:pass@cluster.example.com/db")


def test_health_ready_returns_200_ready_when_healthy(monkeypatch):
    _set_healthy_env(monkeypatch)
    healthy_models = {
        "models_loaded": {"fine_tuned": False, "zero_shot": False, "semantic": False},
        "status": {"fine_tuned": "skipped", "zero_shot": "skipped", "semantic": "skipped"},
        "template_embeddings_cached": False,
    }

    with patch("app.main.initialize_models", return_value=healthy_models["status"]), \
         patch("app.main.get_model_status", return_value=healthy_models), \
         patch("app.main.start_telemetry_worker"), \
         patch("app.main.shutdown_telemetry_worker"):
        with TestClient(main_module.app) as client:
            res = client.get("/health/ready")

    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ready"
    assert body["ready"] is True
    assert body["degraded"] is False


def test_health_ready_returns_503_when_startup_initialization_throws(monkeypatch):
    _set_healthy_env(monkeypatch)
    not_loaded_models = {
        "models_loaded": {"fine_tuned": False, "zero_shot": False, "semantic": False},
        "status": {"fine_tuned": "not_loaded", "zero_shot": "not_loaded", "semantic": "not_loaded"},
        "template_embeddings_cached": False,
    }

    with patch("app.main.initialize_models", side_effect=RuntimeError("Model download timeout")), \
         patch("app.main.get_model_status", return_value=not_loaded_models), \
         patch("app.main.start_telemetry_worker"), \
         patch("app.main.shutdown_telemetry_worker"):
        with TestClient(main_module.app) as client:
            res = client.get("/health/ready")

    assert res.status_code == 503
    body = res.json()
    assert body["status"] == "not_ready"
    assert body["ready"] is False
    assert body["degraded"] is True
    assert "startup_initialization_error" in body["reasons"]


def test_health_ready_returns_503_when_model_status_failed(monkeypatch):
    _set_healthy_env(monkeypatch)
    monkeypatch.setenv("USE_REAL_AI", "true")
    failed_models = {
        "models_loaded": {"fine_tuned": False, "zero_shot": False, "semantic": True},
        "status": {"fine_tuned": "failed", "zero_shot": "skipped_lightweight", "semantic": "configured_remote"},
        "template_embeddings_cached": False,
    }

    with patch("app.main.initialize_models", return_value=failed_models["status"]), \
         patch("app.main.get_model_status", return_value=failed_models), \
         patch("app.main.start_telemetry_worker"), \
         patch("app.main.shutdown_telemetry_worker"):
        with TestClient(main_module.app) as client:
            res = client.get("/health/ready")

    assert res.status_code == 503
    body = res.json()
    assert body["status"] == "degraded"
    assert body["ready"] is False
    assert body["degraded"] is True
    assert "model_initialization_failed:fine_tuned" in body["reasons"]


def test_health_ready_returns_503_when_required_dependencies_missing(monkeypatch):
    _set_healthy_env(monkeypatch)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HF_API_KEY", raising=False)
    monkeypatch.delenv("HF_API_TOKEN", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    healthy_models = {
        "models_loaded": {"fine_tuned": False, "zero_shot": False, "semantic": False},
        "status": {"fine_tuned": "skipped", "zero_shot": "skipped", "semantic": "skipped"},
        "template_embeddings_cached": False,
    }

    with patch("app.main.initialize_models", return_value=healthy_models["status"]), \
         patch("app.main.get_model_status", return_value=healthy_models), \
         patch("app.main.start_telemetry_worker"), \
         patch("app.main.shutdown_telemetry_worker"):
        with TestClient(main_module.app) as client:
            res = client.get("/health/ready")

    assert res.status_code == 503
    body = res.json()
    assert body["ready"] is False
    assert "embeddings_unavailable:huggingface" in body["reasons"]
    assert "llm_provider_keys_missing" in body["reasons"]


def test_health_ready_distinguishes_degraded_from_full_readiness(monkeypatch):
    _set_healthy_env(monkeypatch)
    monkeypatch.delenv("MONGODB_URI", raising=False)
    healthy_models = {
        "models_loaded": {"fine_tuned": False, "zero_shot": False, "semantic": False},
        "status": {"fine_tuned": "skipped", "zero_shot": "skipped", "semantic": "skipped"},
        "template_embeddings_cached": False,
    }

    with patch("app.main.initialize_models", return_value=healthy_models["status"]), \
         patch("app.main.get_model_status", return_value=healthy_models), \
         patch("app.main.start_telemetry_worker"), \
         patch("app.main.shutdown_telemetry_worker"):
        with TestClient(main_module.app) as client:
            res = client.get("/health/ready")

    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "degraded"
    assert body["ready"] is True
    assert body["degraded"] is True
    assert "vector_db_not_configured" in body["reasons"]


def test_root_accepts_head_for_render_health_checks():
    with TestClient(main_module.app) as client:
        res_get = client.get("/")
        res_head = client.head("/")
    assert res_get.status_code == 200
    assert res_head.status_code == 200
