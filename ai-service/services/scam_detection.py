import re
import logging
import os
from typing import Dict, List, Tuple, Optional
import asyncio
import numpy as np
import json

# Deployment toggle: keep real AI disabled for lightweight production deployments.
USE_REAL_AI = os.getenv("USE_REAL_AI", "false").lower() == "true"
PRELOAD_HEAVY_MODELS = os.getenv("PRELOAD_HEAVY_MODELS", "false").lower() == "true"

# Heavy ML/transformers/sklearn imports are lazy-loaded inside local-model functions to minimize production RAM.

# STEP 6: Import Hybrid Intelligence module
from services.hybrid_intelligence import calculate_hybrid_score, merge_scores_from_pipeline, explain_hybrid_score
from services.rag_retrieval import embed_query, retrieve_chunks, format_context
from services.llm_service import evaluate_risk_with_llm

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Suspicious phrases with their risk scores - Enhanced patterns
SUSPICIOUS_PHRASES = {
    # Payment requests
    "registration fee": 0.4,
    "training fee": 0.3,
    "processing fee": 0.3,
    "equipment fee": 0.3,
    "equipment payment": 0.3,
    "background check fee": 0.3,
    "start-up fee": 0.4,
    "administrative fee": 0.3,
    "application fee": 0.4,
    "pay to start": 0.3,
    "wire transfer": 0.4,
    "western union": 0.4,
    "gift card": 0.3,
    "bitcoin": 0.3,
    "cryptocurrency": 0.2,
    "send payment": 0.45,
    "payment to confirm slot": 0.5,
    "deposit required": 0.4,
    "booking fee": 0.35,
    "confirmation fee": 0.3,
    
    # Unrealistic salary claims
    "earn $": 0.2,
    "earn money fast": 0.3,
    "earn $3000 weekly": 0.4,
    "earn thousands weekly": 0.4,
    "high salary no experience": 0.3,
    "unrealistic salary": 0.3,
    "high salary": 0.2,
    "$3000 weekly": 0.4,
    "$2000 daily": 0.4,
    "weekly income": 0.2,
    "daily income": 0.2,
    "$200 daily": 0.45,
    "high pay part-time": 0.3,
    
    # Suspicious recruitment process
    "no interview required": 0.2,
    "urgent hiring": 0.2,
    "urgent hiring today": 0.3,
    "limited positions": 0.2,
    "limited slots available": 0.3,
    "immediate start": 0.2,
    "start immediately": 0.2,
    "no experience needed": 0.1,
    "no experience required": 0.1,
    "instant hiring": 0.2,
    "hire today": 0.2,
    
    # Work-from-home scams
    "work from home": 0.1,
    "remote work": 0.1,
    "work from anywhere": 0.1,
    
    # Pressure tactics
    "limited time": 0.2,
    "act now": 0.2,
    "don't miss out": 0.2,
    "exclusive offer": 0.2,
    "special opportunity": 0.1,
    
    # General scam indicators
    "easy money": 0.3,
    "quick money": 0.3,
    "guaranteed income": 0.3,
    "risk-free": 0.2,
    "get rich quick": 0.3,
    
    # Messaging platform recruitment
    "contact recruiter on telegram": 0.4,
    "whatsapp recruiter": 0.35,
    "contact on telegram": 0.35,
    "dm recruiter": 0.3,
    "message recruiter": 0.3,
    "telegram recruiter": 0.35,
}

# Reason mapping for detected phrases - Enhanced explanations
PHRASE_REASONS = {
    # Payment requests
    "registration fee": "registration fee requested",
    "training fee": "training fee required",
    "processing fee": "processing fee requested",
    "equipment fee": "payment for equipment required",
    "equipment payment": "equipment payment requested",
    "background check fee": "payment for background check",
    "start-up fee": "start-up fee required",
    "administrative fee": "administrative fee requested",
    "application fee": "application fee required",
    "pay to start": "payment required for employment",
    "wire transfer": "suspicious payment method",
    "western union": "untraceable payment method",
    "gift card": "unusual payment request",
    "bitcoin": "cryptocurrency payment request",
    "cryptocurrency": "digital currency payment request",
    "send payment": "payment required before hiring",
    "payment to confirm slot": "payment required to confirm position",
    "deposit required": "deposit required for position",
    "booking fee": "booking fee required for position",
    "confirmation fee": "confirmation fee requested",
    
    # Unrealistic salary claims
    "earn $": "unrealistic salary claim",
    "earn money fast": "get rich quick scheme",
    "earn $3000 weekly": "specific unrealistic income claim",
    "earn thousands weekly": "exaggerated income promise",
    "high salary no experience": "suspicious compensation for no experience",
    "unrealistic salary": "inflated salary claims",
    "high salary": "unrealistic compensation",
    "$3000 weekly": "specific unrealistic weekly income",
    "$2000 daily": "specific unrealistic daily income",
    "weekly income": "income guarantee suspicious",
    "daily income": "daily income guarantee suspicious",
    "$200 daily": "unrealistic daily salary claim",
    "high pay part-time": "high pay claim for part-time work",
    
    # Suspicious recruitment process
    "no interview required": "suspicious hiring process",
    "urgent hiring": "high pressure tactics",
    "urgent hiring today": "extreme urgency pressure",
    "limited positions": "scarcity pressure",
    "limited slots available": "limited availability pressure",
    "immediate start": "unrealistic timeline",
    "start immediately": "immediate start pressure",
    "no experience needed": "suspiciously low requirements",
    "no experience required": "no qualifications needed",
    "instant hiring": "instant hiring suspicious",
    "hire today": "same-day hiring pressure",
    
    # Work-from-home scams
    "work from home": "remote work emphasis",
    "remote work": "remote work focus",
    "work from anywhere": "location flexibility emphasis",
    
    # Pressure tactics
    "limited time": "time pressure tactic",
    "act now": "immediate action pressure",
    "don't miss out": "fear of missing loss tactic",
    "exclusive offer": "exclusivity pressure",
    "special opportunity": "special opportunity pressure",
    
    # General scam indicators
    "easy money": "easy money promise",
    "quick money": "quick money guarantee",
    "guaranteed income": "income guarantee suspicious",
    "risk-free": "risk-free claim suspicious",
    "get rich quick": "get rich quick scheme",
    
    # Messaging platform recruitment
    "contact recruiter on telegram": "recruiter directing communication to Telegram",
    "whatsapp recruiter": "external messaging platform used for hiring",
    "contact on telegram": "recruiter communication via encrypted messaging app",
    "dm recruiter": "recruiter communication via messaging app",
    "message recruiter": "recruiter communication via messaging app",
    "telegram recruiter": "external messaging platform used for hiring",
}

# Global classifiers (pre-loaded for performance)
_fine_tuned_classifier = None
_zero_shot_classifier = None
_semantic_model = None
_model_loading_status = {
    "fine_tuned": "not_loaded",
    "zero_shot": "not_loaded",
    "semantic": "not_loaded"
}
_template_embeddings = None  # Cache for scam template embeddings

# Deployment toggle: keep real AI disabled for lightweight production deployments.
# (USE_REAL_AI is defined at the top of the file for conditional imports)

# Known scam templates for semantic similarity
SCAM_TEMPLATES = [
    "Work from home and earn thousands weekly with no experience.",
    "Earn $3000 weekly working from home. Pay registration fee to start.",
    "Immediate start available. No interview required. High salary guaranteed.",
    "Limited positions available. Act now for this special opportunity.",
    "Get rich quick with this work-from-home job. No experience needed.",
    "Pay small fee to start earning thousands from home immediately.",
    "Urgent hiring today. High pay with no experience required.",
    "Work from anywhere and earn guaranteed income. Start immediately.",
    "Limited time offer. Easy money from home. No interview needed.",
    "Earn money fast with this remote opportunity. Pay to start today.",
]

# Zero-shot classification candidate labels
DEFAULT_CANDIDATE_LABELS = ["legitimate job", "job scam", "phishing"]

REGEX_RULES = [
    {
        "pattern": r"\b(?:registration|training|processing|application|administrative|background check|start[-\s]?up)\s+fee\b",
        "score": 0.35,
        "reason": "registration fee requested",
    },
    {
        "pattern": r"\b(?:earn\s*\$?\s*\d{3,6}\s*(?:per\s*)?(?:week|weekly)|\$\s*\d{3,6}\s*(?:per\s*)?(?:week|weekly))\b",
        "score": 0.35,
        "reason": "unrealistic salary claim",
    },
    {
        "pattern": r"\b(?:earn\s*\$?\s*\d{3,6}\s*(?:per\s*)?(?:day|daily)|\$\s*\d{3,6}\s*(?:per\s*)?(?:day|daily))\b",
        "score": 0.4,
        "reason": "unrealistic salary claim",
    },
    {
        "pattern": r"\b(?:no\s+interview\s+required|without\s+interview)\b",
        "score": 0.25,
        "reason": "suspicious hiring process",
    },
    {
        "pattern": r"\b(?:urgent\s+hiring(?:\s+today)?|hire\s+today|start\s+immediately|immediate\s+start)\b",
        "score": 0.25,
        "reason": "high pressure tactics",
    },
    # Messaging platform recruitment patterns
    {
        "pattern": r"\b(?:contact\s+(?:recruiter|me|us)\s+(?:on|via|through)\s+(?:telegram|whatsapp|signal|discord|skype))\b",
        "score": 0.4,
        "reason": "recruiter directing communication to external messaging platform",
    },
    {
        "pattern": r"\b(?:telegram|whatsapp|signal|discord|skype)\s+(?:recruiter|manager|hr|contact)\b",
        "score": 0.35,
        "reason": "external messaging platform used for hiring",
    },
    {
        "pattern": r"\b(?:dm\s+recruiter|message\s+recruiter|chat\s+recruiter)\b",
        "score": 0.3,
        "reason": "recruiter communication via messaging app",
    },
    {
        "pattern": r"\b(?:contact\s+(?:on|via)\s+(?:telegram|whatsapp|signal|discord|skype))\b",
        "score": 0.35,
        "reason": "recruiter communication via encrypted messaging app",
    },
    # Payment confirmation and deposit patterns
    {
        "pattern": r"\b(?:send\s+payment|make\s+payment|payment\s+to\s+confirm|payment\s+for\s+confirmation)\b",
        "score": 0.45,
        "reason": "payment required before hiring",
    },
    {
        "pattern": r"\b(?:payment\s+to\s+confirm\s+(?:slot|position|job|spot))\b",
        "score": 0.5,
        "reason": "payment required to confirm position",
    },
    {
        "pattern": r"\b(?:deposit\s+required|security\s+deposit|refundable\s+deposit)\b",
        "score": 0.4,
        "reason": "deposit required for position",
    },
    {
        "pattern": r"\b(?:booking\s+fee|reservation\s+fee|slot\s+fee)\b",
        "score": 0.35,
        "reason": "booking fee required for position",
    },
    {
        "pattern": r"\b(?:confirmation\s+fee|verification\s+fee|processing\s+fee)\b",
        "score": 0.3,
        "reason": "confirmation fee requested",
    },
    # Enhanced salary patterns with thresholds
    {
        "pattern": r"\b\$\s*([2-9]\d{2}|\d{4,})\s*(?:per\s*)?(?:day|daily)\b",
        "score": 0.45,
        "reason": "unrealistic daily salary claim",
    },
    {
        "pattern": r"\b\$\s*([1-9]\d{3,})\s*(?:per\s*)?(?:week|weekly)\b",
        "score": 0.45,
        "reason": "unrealistic weekly salary claim",
    },
    {
        "pattern": r"\b(?:high\s+pay|high\s+salary|excellent\s+pay)\s+(?:part\s+time|part-time)\b",
        "score": 0.3,
        "reason": "high pay claim for part-time work",
    },
    {
        "pattern": r"\b(?:high\s+pay|high\s+salary|excellent\s+pay)\s+(?:no\s+experience|without\s+experience)\b",
        "score": 0.35,
        "reason": "high pay claim with no experience required",
    },
]


def _parse_float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
        return min(max(value, 0.0), 1.0)
    except ValueError:
        logger.warning("Invalid float value for %s=%s, using default %s", name, raw, default)
        return default


def _parse_labels_env() -> List[str]:
    raw = os.getenv("SCAM_CANDIDATE_LABELS", "")
    if not raw.strip():
        return DEFAULT_CANDIDATE_LABELS
    labels = [item.strip() for item in raw.split(",") if item.strip()]
    if not labels:
        return DEFAULT_CANDIDATE_LABELS
    if "job scam" not in [label.lower() for label in labels]:
        labels.append("job scam")
    return labels


CANDIDATE_LABELS = _parse_labels_env()


COMPONENT_WEIGHTS = {
    "rule": _parse_float_env("SCAM_RULE_WEIGHT", 0.7),  # Increased from 0.5 to 0.7
    "zero_shot": _parse_float_env("SCAM_ZERO_SHOT_WEIGHT", 0.15),  # Decreased from 0.15 to 0.15
    "similarity": _parse_float_env("SCAM_SIMILARITY_WEIGHT", 0.15),  # Decreased from 0.35 to 0.15
}

RISK_THRESHOLDS = {
    "low": _parse_float_env("SCAM_RISK_LOW_MAX", 0.35),    # < 35%  → Low risk
    "medium": _parse_float_env("SCAM_RISK_MEDIUM_MAX", 0.65),  # 35-65% → Medium risk
    # > 65% → High risk
}

# Pre-compiled regex patterns for performance
COMPILED_REGEX_RULES = []
for rule in REGEX_RULES:
    COMPILED_REGEX_RULES.append({
        "pattern": re.compile(rule["pattern"]),
        "score": rule["score"],
        "reason": rule["reason"]
    })

def initialize_models():
    """Initialize and pre-load all models for optimal performance."""
    global _fine_tuned_classifier, _zero_shot_classifier, _semantic_model, _model_loading_status, _template_embeddings
    
    logger.info("Initializing AI models for performance optimization...")

    if not USE_REAL_AI:
        logger.info("USE_REAL_AI is disabled; skipping heavyweight model loading and using heuristic fallback mode")
        _model_loading_status["fine_tuned"] = "skipped"
        _model_loading_status["zero_shot"] = "skipped"
        _model_loading_status["semantic"] = "skipped"
        _fine_tuned_classifier = None
        _zero_shot_classifier = None
        _semantic_model = None
        _template_embeddings = None
        return _model_loading_status
    
    # Initialize fine-tuned classifier (DistilBERT)
    model_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "models", "scam-classifier"))
    if os.path.exists(model_path):
        try:
            from transformers import pipeline
            logger.info(f"Loading fine-tuned classifier from {model_path}...")
            _fine_tuned_classifier = pipeline(
                "text-classification",
                model=model_path,
                tokenizer=model_path,
                device=-1  # Use CPU
            )
            _model_loading_status["fine_tuned"] = "loaded"
            logger.info("Fine-tuned classifier loaded successfully")
        except Exception as e:
            logger.error(f"Failed to load fine-tuned classifier: {e}")
            _model_loading_status["fine_tuned"] = "failed"
            _fine_tuned_classifier = None
    else:
        logger.info(f"Fine-tuned classifier directory not found at {model_path}. Skipping.")
        _model_loading_status["fine_tuned"] = "not_found"
        _fine_tuned_classifier = None

    # Initialize zero-shot classifier (fallback)
    if _fine_tuned_classifier is None:
        if PRELOAD_HEAVY_MODELS:
            try:
                from transformers import pipeline
                logger.info("Loading zero-shot classifier (facebook/bart-large-mnli) as fallback...")
                _zero_shot_classifier = pipeline(
                    "zero-shot-classification",
                    model="facebook/bart-large-mnli",
                    device=-1  # Use CPU
                )
                _model_loading_status["zero_shot"] = "loaded"
                logger.info("Zero-shot classifier loaded successfully")
            except Exception as e:
                logger.error(f"Failed to load zero-shot classifier: {e}")
                _model_loading_status["zero_shot"] = "failed"
                _zero_shot_classifier = None
        else:
            logger.info("PRELOAD_HEAVY_MODELS is disabled; skipping 1.6GB facebook/bart-large-mnli to optimize startup and memory")
            _model_loading_status["zero_shot"] = "skipped_lightweight"
            _zero_shot_classifier = None
    else:
        logger.info("Skipping zero-shot classifier since fine-tuned model is available")
        _model_loading_status["zero_shot"] = "skipped"
    
    # Initialize semantic model
    provider = os.getenv("EMBEDDING_PROVIDER", "huggingface").strip().lower()
    if provider == "huggingface":
        logger.info("Remote embedding provider ('huggingface') configured. Skipping local semantic model.")
        _model_loading_status["semantic"] = "configured_remote"
        _semantic_model = None
        _template_embeddings = None
    else:
        try:
            from sentence_transformers import SentenceTransformer
            logger.info("Loading semantic similarity model...")
            _semantic_model = SentenceTransformer('all-MiniLM-L6-v2')
            _model_loading_status["semantic"] = "loaded"
            logger.info("Semantic similarity model loaded successfully")
            
            # Pre-cache template embeddings for performance
            logger.info("Pre-caching scam template embeddings...")
            _template_embeddings = _semantic_model.encode(SCAM_TEMPLATES)
            logger.info(f"Cached {len(_template_embeddings)} template embeddings")
            
        except Exception as e:
            logger.error(f"Failed to load semantic model: {e}")
            _model_loading_status["semantic"] = "failed"
            _semantic_model = None
            _template_embeddings = None
    
    logger.info("Model initialization completed")
    return _model_loading_status

def get_model_status():
    """Get current model loading status for health checks."""
    return {
        "models_loaded": {
            "fine_tuned": _model_loading_status.get("fine_tuned") == "loaded",
            "zero_shot": _model_loading_status.get("zero_shot") == "loaded",
            "semantic": _model_loading_status.get("semantic") in ("loaded", "configured_remote")
        },
        "status": _model_loading_status,
        "template_embeddings_cached": _template_embeddings is not None
    }

def preprocess_text(text: str) -> str:
    if not text:
        return ""
    
    # Convert to lowercase
    text = text.lower()
    
    # Remove extra whitespace and normalize spaces
    text = re.sub(r'\s+', ' ', text.strip())
    
    return text

def _normalize_phrase_hits(raw_hits: List[Tuple[int, str]]) -> List[str]:
    """Order hits by source position and remove generic duplicates."""
    if not raw_hits:
        return []

    ordered = sorted(raw_hits, key=lambda item: item[0])
    deduped: List[str] = []
    seen = set()

    for _, phrase in ordered:
        if phrase in seen:
            continue
        seen.add(phrase)
        deduped.append(phrase)

    if "earn $" in deduped and any(
        phrase.startswith("earn $") and phrase != "earn $" for phrase in deduped
    ):
        deduped = [phrase for phrase in deduped if phrase != "earn $"]

    if "high salary" in deduped and "high salary no experience" in deduped:
        deduped = [phrase for phrase in deduped if phrase != "high salary"]

    if "$3000 weekly" in deduped and "earn $3000 weekly" in deduped:
        deduped = [phrase for phrase in deduped if phrase != "$3000 weekly"]

    return deduped


def detect_suspicious_phrases(text: str) -> Tuple[List[str], float, Dict[str, str]]:
    """Detect suspicious phrases in text and calculate rule-based score."""
    detected_hits: List[Tuple[int, str]] = []
    total_score = 0.0
    reason_overrides: Dict[str, str] = {}
    
    # Use simple phrase matching
    for phrase, score in SUSPICIOUS_PHRASES.items():
        position = text.find(phrase)
        if position != -1:
            detected_hits.append((position, phrase))
            total_score += score

    # Use pre-compiled regex patterns for better performance
    for rule in COMPILED_REGEX_RULES:
        for match in rule["pattern"].finditer(text):
            matched_phrase = re.sub(r"\s+", " ", match.group(0).strip().lower())
            detected_hits.append((match.start(), matched_phrase))
            reason_overrides[matched_phrase] = rule["reason"]
            total_score += rule["score"]

    detected_phrases = _normalize_phrase_hits(detected_hits)
    
    # Clamp score between 0 and 1
    rule_score = min(total_score, 1.0)
    
    return detected_phrases, rule_score, reason_overrides

def get_phrase_scores(detected_phrases: List[str], reason_overrides: Optional[Dict[str, str]] = None) -> List[Dict]:
    """Get per-phrase confidence scores."""
    reason_overrides = reason_overrides or {}
    phrase_scores = []
    
    def categorize_phrase(phrase, reason):
        text = f"{phrase} {reason}".lower()
        if any(w in text for w in ["fee", "payment", "wire transfer", "gift card", "crypto", "deposit", "upfront"]):
            return "payment_request"
        if any(w in text for w in ["salary", "weekly", "monthly", "daily", "hourly", "compensation", "$"]):
            return "unrealistic_salary"
        if any(w in text for w in ["urgent", "immediately", "limited slots", "hurry", "act fast", "pressure"]):
            return "pressure_tactic"
        if any(w in text for w in ["work from home", "remote", "wfh"]):
            return "work_from_home"
        if any(w in text for w in ["domain", "gmail", "yahoo", "hotmail", "outlook", "email service"]):
            return "domain_risk"
        if any(w in text for w in ["telegram", "whatsapp", "signal", "off-platform"]):
            return "off_platform_contact"
        if any(w in text for w in ["shortened link", "bitly", "tinyurl", "obfuscated", "redirect"]):
            return "link_obfuscation"
        return "other"

    for phrase in detected_phrases:
        phrase_score = SUSPICIOUS_PHRASES.get(phrase, 0.1)
        reason = reason_overrides.get(phrase) or PHRASE_REASONS.get(phrase, f"suspicious phrase: {phrase}")
        category = categorize_phrase(phrase, reason)
        phrase_scores.append({
            "phrase": phrase,
            "confidence": min(phrase_score, 1.0),
            "reason": reason,
            "category": category
        })
    
    # Sort by confidence descending
    phrase_scores.sort(key=lambda x: x["confidence"], reverse=True)
    return phrase_scores

def generate_reasons(detected_phrases: List[str], reason_overrides: Optional[Dict[str, str]] = None) -> List[str]:
    """Generate human-readable reasons from detected phrases."""
    reason_overrides = reason_overrides or {}
    reasons = []
    for phrase in detected_phrases:
        reason = reason_overrides.get(phrase) or PHRASE_REASONS.get(phrase, f"suspicious phrase: {phrase}")
        if reason not in reasons:
            reasons.append(reason)
    return reasons

def get_zero_shot_classifier():
    """Get pre-loaded zero-shot classifier (synchronous for performance)."""
    return _zero_shot_classifier

def get_semantic_model():
    """Get pre-loaded semantic model (synchronous for performance)."""
    return _semantic_model

def fallback_heuristic_score(text: str) -> float:
    """Fallback scoring when NLP model is unavailable."""
    score = 0.0
    
    # Check for common scam indicators
    scam_indicators = [
        "urgent", "immediate", "asap", "now", "today",
        "money", "cash", "payment", "fee", "cost",
        "easy", "simple", "quick", "fast", "guaranteed",
        "limited", "exclusive", "special", "unique"
    ]
    
    text_lower = text.lower()
    word_count = len(text_lower.split())
    
    # Base score on scam indicator density
    indicator_count = sum(1 for indicator in scam_indicators if indicator in text_lower)
    indicator_density = indicator_count / max(word_count, 1)
    
    # Additional factors
    if word_count < 20:  # Very short texts are suspicious
        score += 0.2
    if any(char.isdigit() for char in text):  # Contains numbers (often amounts)
        score += 0.1
    if text.count('!') > 1:  # Excessive exclamation marks
        score += 0.1
    
    score += min(indicator_density * 0.3, 0.4)
    
    return min(score, 1.0)

def get_zero_shot_score(text: str) -> float:
    """Get AI classification score (fine-tuned model or zero-shot fallback).
    
    Uses calibrated output from the fine-tuned DistilBERT model.
    Since the model may output probabilities in a narrow range (e.g. 0.54–0.80
    for all classes), we apply linear rescaling relative to the 0.5 decision boundary:
        calibrated = (raw_scam_prob - 0.5) / 0.5, clipped to [0, 1]
    This maps:
        - raw 0.50 (pure uncertainty) → calibrated 0.0
        - raw 0.80 (strong scam signal) → calibrated 0.6
        - raw 1.00 (max scam signal)   → calibrated 1.0
    For 'legitimate' predictions, we invert: calibrated = 1.0 - (raw_legit_prob - 0.5) / 0.5
    """
    global _fine_tuned_classifier, _zero_shot_classifier

    if not USE_REAL_AI:
        return fallback_heuristic_score(text)
    
    # 1. Try fine-tuned classifier first
    if _fine_tuned_classifier is not None:
        try:
            result = _fine_tuned_classifier(text)
            if result and len(result) > 0:
                # result format: [{'label': 'scam', 'score': 0.98}]
                label = result[0]['label']
                raw_score = result[0]['score']
                
                # Calibrate: remap confidence relative to 0.5 boundary
                # raw_score here is P(predicted_label), so:
                #   label='scam'      => scam_prob = raw_score
                #   label='legitimate'=> scam_prob = 1.0 - raw_score
                if label == 'scam' or label == 'LABEL_1':
                    scam_prob = raw_score
                elif label == 'legitimate' or label == 'LABEL_0':
                    scam_prob = 1.0 - raw_score
                else:
                    scam_prob = raw_score
                
                # Linear calibration: stretch [0.5, 1.0] → [0.0, 1.0]
                calibrated = max(0.0, min(1.0, (scam_prob - 0.5) / 0.5))
                return calibrated
        except Exception as e:
            logger.warning(f"Fine-tuned classifier scoring failed: {e}. Falling back to zero-shot/heuristic.")
            
    # 2. Fallback to zero-shot classifier
    classifier = get_zero_shot_classifier()
    if classifier is None:
        return fallback_heuristic_score(text)
    
    try:
        # Use zero-shot classification
        result = classifier(text, CANDIDATE_LABELS)
        
        # Extract scam probability from the classification result
        labels = None
        scores = None
        if isinstance(result, dict):
            labels = result.get('labels')
            scores = result.get('scores')
        elif hasattr(result, 'labels') and hasattr(result, 'scores'):
            labels = result.labels
            scores = result.scores
            
        if labels and scores:
            if 'job scam' in labels:
                scam_index = labels.index('job scam')
                scam_score = scores[scam_index]
                if 'phishing' in labels:
                    phishing_index = labels.index('phishing')
                    phishing_score = scores[phishing_index]
                    scam_score = max(scam_score, phishing_score * 0.8)
                return min(scam_score, 1.0)
            else:
                return min(max(scores), 1.0)
        else:
            return fallback_heuristic_score(text)
            
    except Exception as e:
        logger.warning(f"Zero-shot classification failed: {e}")
        return fallback_heuristic_score(text)

def get_semantic_similarity_score(text: str) -> Tuple[float, List[str]]:
    """Get semantic similarity score with known scam templates."""
    if not USE_REAL_AI:
        return 0.0, []

    model = get_semantic_model()
    
    if model is None or _template_embeddings is None:
        return 0.0, []
    
    try:
        from sklearn.metrics.pairwise import cosine_similarity

        # Encode the input text
        text_embedding = model.encode([text])
        
        # Use pre-cached template embeddings
        similarities = cosine_similarity(text_embedding, _template_embeddings)[0]
        
        # Find maximum similarity and matching templates
        max_similarity = np.max(similarities)
        matching_indices = np.where(similarities > 0.7)[0]  # Threshold for similarity
        
        matching_templates = [SCAM_TEMPLATES[i] for i in matching_indices]
        
        return float(max_similarity), matching_templates
        
    except Exception as e:
        logger.warning(f"Semantic similarity analysis failed: {e}")
        return 0.0, []

def calculate_risk_level(score: float) -> str:
    """Calculate risk level based on scam probability score."""
    low_threshold = min(RISK_THRESHOLDS["low"], RISK_THRESHOLDS["medium"])
    medium_threshold = max(RISK_THRESHOLDS["low"], RISK_THRESHOLDS["medium"])

    if score < low_threshold:
        return "Low"
    elif score <= medium_threshold:
        return "Medium"
    else:
        return "High"


def measure_text_complexity(text: str) -> float:
    """
    STEP 4a: Measure text complexity to determine if AI verification is needed.
    
    Higher complexity may indicate legitimate detailed job descriptions that
    need AI verification (vs simple scam templates that rules catch easily).
    
    Factors measured:
    - Word count
    - Vocabulary diversity
    - Sentence complexity
    - Technical terminology
    
    Returns:
        float: Complexity score 0-1, where:
        - 0.0-0.3: Simple text (likely low-effort scam)
        - 0.3-0.6: Moderate complexity (needs verification)
        - 0.6-1.0: High complexity (needs detailed AI analysis)
    """
    # Normalize word count (complex = longer)
    words = text.lower().split()
    word_count_score = min(len(words) / 300, 1.0)  # Normalize to 300 words
    
    # Vocabulary diversity (Hapax Legomena ratio)
    unique_words = set(w for w in words if len(w) > 3)
    vocab_diversity = len(unique_words) / max(len(words), 1)
    
    # Sentence complexity (average words per sentence)
    sentences = [s.strip() for s in text.split('.') if s.strip()]
    avg_sentence_length = sum(len(s.split()) for s in sentences) / max(len(sentences), 1)
    sentence_complexity = min(avg_sentence_length / 25, 1.0)  # Normalize to 25 words/sentence
    
    # Technical/professional terminology
    tech_keywords = [
        'develop', 'engineer', 'architect', 'implement', 'deploy', 'api', 
        'database', 'framework', 'stack', 'requirements', 'qualifications',
        'responsibilities', 'compensation', 'benefits', 'schedule', 'location'
    ]
    tech_score = len([w for w in words if w in tech_keywords]) / max(len(words), 1)
    
    # Combined complexity (weighted)
    complexity = (
        0.25 * word_count_score +
        0.25 * vocab_diversity +
        0.25 * sentence_complexity +
        0.25 * tech_score
    )
    
    return min(complexity, 1.0)

def calculate_heuristic_confidence(suspicious_phrases: List[str], rule_score: float) -> float:
    """
    STEP 4b: Calculate confidence in the heuristic assessment.
    
    High confidence = strong rule-based signals, clear scam patterns
    Low confidence = ambiguous signals, edge cases that need AI verification
    
    Factors:
    - Number of detected phrases (more = higher confidence)
    - Phrase score (higher = higher confidence)
    - Rule score magnitude (closer to 0 or 1 = higher confidence)
    
    Returns:
        float: Confidence score 0-1
    """
    # Confidence from phrase count (5+ phrases = very high confidence)
    phrase_count_confidence = min(len(suspicious_phrases) / 5, 1.0)
    
    # Confidence from score extremeness (confidence high at 0 or 1, low at 0.5)
    # This measures how close to a decision boundary we are
    distance_from_0_5 = abs(rule_score - 0.5)
    score_extremeness = distance_from_0_5 * 2  # Scale to 0-1
    
    # Combined confidence (weighted)
    confidence = (
        0.4 * phrase_count_confidence +  # Multiple phrases = high confidence
        0.6 * score_extremeness          # Extreme scores = high confidence
    )
    
    return min(confidence, 1.0)

def should_call_ai(
    heuristic_score: int,
    text_complexity: float,
    heuristic_confidence: float,
    suspicious_phrase_count: int
) -> Dict:
    """
    STEP 4c: Smart trigger to decide if AI models should be called.
    
    Decision logic:
    - HIGH risk (score > 40): Skip AI (already conclusive)
    - Complex text (complexity > 0.5): Use AI for verification (might be sophisticated scam)
    - LOW risk + HIGH confidence: Skip AI
    - MEDIUM/unclear: Use AI for verification
    
    Also consider:
    - Text complexity: Complex text may hide sophisticated scams
    - Heuristic confidence: Low confidence = definitely use AI
    - Phrase count: Very high count = high confidence, can skip
    
    Args:
        heuristic_score: Risk score 0-100
        text_complexity: Complexity 0-1
        heuristic_confidence: Confidence 0-1
        suspicious_phrase_count: Number of detected phrases
        
    Returns:
        Dict with:
        - should_call_ai: bool - whether to invoke AI models
        - reason: str - explanation for decision
        - ai_confidence_threshold: float - if calling AI, what confidence level needed
    """
    # Check if AI execution is forced via environment variable (e.g. in tests/validation)
    if os.getenv("FORCE_AI") == "true" or os.getenv("FORCE_AI") == "1":
        return {
            "should_call_ai": True,
            "reason": "AI execution forced via environment variable",
            "ai_confidence_threshold": 0.5,
        }

    # Rule 1: HIGH RISK - Skip AI entirely (conclusive)
    if heuristic_score > 40:
        return {
            "should_call_ai": False,
            "reason": "HIGH risk score (>40) - AI models not needed",
            "ai_confidence_threshold": None,
        }
    
    # Rule 2: Very high confidence (5+ phrases) - Skip AI
    if suspicious_phrase_count >= 5 and heuristic_score > 20:
        return {
            "should_call_ai": False,
            "reason": f"High confidence from {suspicious_phrase_count} detected phrases",
            "ai_confidence_threshold": None,
        }
    
    # Rule 3: Complex text - Call AI to verify (might be sophisticated scam or legitimate)
    if text_complexity > 0.5:
        return {
            "should_call_ai": True,
            "reason": f"Complex text ({text_complexity:.2f}) requires AI verification",
            "ai_confidence_threshold": 0.6,  # Need stronger confidence from AI
        }
    
    # Rule 4: MEDIUM RANGE with LOW confidence - Definitely call AI
    if 20 < heuristic_score <= 40 and heuristic_confidence < 0.5:
        return {
            "should_call_ai": True,
            "reason": "MEDIUM risk with LOW confidence - AI verification essential",
            "ai_confidence_threshold": 0.6,
        }
    
    # Rule 5: Low-medium risk boundary - Call AI for verification
    if 15 <= heuristic_score <= 35 and heuristic_confidence < 0.55:
        return {
            "should_call_ai": True,
            "reason": "Ambiguous risk boundary - AI verification recommended",
            "ai_confidence_threshold": 0.5,
        }
    
    # Rule 6: Few phrases but suspicious - Call AI for additional verification
    if 10 < heuristic_score <= 25 and suspicious_phrase_count < 3:
        return {
            "should_call_ai": True,
            "reason": "Limited phrases detected - AI can provide additional context",
            "ai_confidence_threshold": 0.5,
        }
    
    # Default: Skip AI (confident in heuristic assessment)
    return {
        "should_call_ai": False,
        "reason": f"Heuristic assessment conclusive (score={heuristic_score}, confidence={heuristic_confidence:.2f})",
        "ai_confidence_threshold": None,
    }

def calculate_heuristic_risk_score(text: str) -> Tuple[int, str, bool]:
    """
    STEP 3: Calculate preliminary heuristic risk score using only rule-based detection.
    
    This is the FAST path that doesn't require AI models.
    If risk is HIGH, we can skip expensive AI processing entirely.
    
    Args:
        text: Job description text to analyze
        
    Returns:
        Tuple of:
        - heuristic_score (0-100): Risk score on 100-point scale
        - risk_flag ("HIGH", "MEDIUM", "LOW"): Risk classification
        - skip_ai (bool): Whether AI models can be skipped (True if HIGH risk)
        
    Thresholds:
        - heuristic_score > 40 → "HIGH" (skip AI)
        - heuristic_score > 20 → "MEDIUM" (use AI for verification)
        - heuristic_score ≤ 20 → "LOW" (minimal AI needed)
    """
    logger.info("STEP 3: Calculating heuristic risk score (rule-based only)...")
    
    # Step 3a: Preprocess text
    processed_text = preprocess_text(text)
    
    # Step 3b: Apply rule-based detection (no AI)
    suspicious_phrases, rule_score, reason_overrides = detect_suspicious_phrases(processed_text)
    logger.info(f"Rule-based score (0-1): {rule_score:.3f}, detected {len(suspicious_phrases)} suspicious phrases")
    
    # Step 3c: Convert 0-1 score to 0-100 scale
    heuristic_score = int(rule_score * 100)
    logger.info(f"Heuristic score (0-100): {heuristic_score}")
    
    # Step 3d: Apply threshold-based classification
    if heuristic_score > 40:
        risk_flag = "HIGH"
        skip_ai = True  # ✅ HUGE SAVINGS: Skip AI models entirely
        logger.warning(f"⚠️ HIGH RISK DETECTED ({heuristic_score}/100) - AI models will be SKIPPED for cost optimization")
    elif heuristic_score > 20:
        risk_flag = "MEDIUM"
        skip_ai = False  # Use AI for verification
        logger.info(f"MEDIUM risk ({heuristic_score}/100) - AI verification enabled")
    else:
        risk_flag = "LOW"
        skip_ai = False  # Minimal AI usage
        logger.info(f"LOW risk ({heuristic_score}/100) - minimal AI needed")
    
    return heuristic_score, risk_flag, skip_ai

async def analyze_job_scam(text: str, force_ai: bool = False) -> Dict:
    """
    Enhanced detection pipeline for job scam analysis with heuristic optimization.
    
    Pipeline:
    - Step 3: Calculate heuristic risk score (rules only) → Early exit if HIGH
    - Step 4-6: If needed, use AI models for verification/refinement
    
    Args:
        text: Job description text to analyze
        force_ai: If True, bypasses cost optimization and forces AI evaluation.
        
    Returns:
        Dictionary containing scam analysis results with explainable AI metadata
    """
    logger.info(f"Analyzing job text: {text[:100]}...")
    
    # ============================================================================
    # STEP 3: HEURISTIC RISK SCORE - Fast preliminary assessment (no AI costs!)
    # ============================================================================
    heuristic_score, heuristic_flag, skip_ai = calculate_heuristic_risk_score(text)
    
    # Override skip_ai if forced
    if force_ai:
        skip_ai = False
        logger.info("AI evaluation forced via parameter.")
        
    logger.info(f"✓ Heuristic assessment: {heuristic_score}/100 ({heuristic_flag})")
    
    # Preprocessing will be reused below
    processed_text = preprocess_text(text)
    
    # ============================================================================
    # STEP 4: CONDITIONAL AI TRIGGER - Smart decision on when to call AI
    # ============================================================================
    # Detect suspicious phrases (needed for confidence calculation)
    suspicious_phrases, rule_score, reason_overrides = detect_suspicious_phrases(processed_text)
    logger.info(f"Rule-based score: {rule_score:.3f}, phrases: {suspicious_phrases}")
    
    # Get per-phrase confidence scores
    phrase_scores = get_phrase_scores(suspicious_phrases, reason_overrides)
    
    # Measure text complexity and heuristic confidence
    text_complexity = measure_text_complexity(text)
    heuristic_confidence = calculate_heuristic_confidence(suspicious_phrases, rule_score)
    
    logger.info(f"Text Complexity: {text_complexity:.2f} | Heuristic Confidence: {heuristic_confidence:.2f}")
    
    # Smart trigger: Should we call AI?
    ai_decision = should_call_ai(
        heuristic_score,
        text_complexity,
        heuristic_confidence,
        len(suspicious_phrases)
    )
    
    logger.info(f"AI Decision: {ai_decision['reason']}")
    
    # Override skip_ai if forced
    if force_ai:
        skip_ai = False
        ai_decision["should_call_ai"] = True
        logger.info("AI evaluation forced via parameter. Bypassing cost optimization.")
    else:
        # Override skip_ai based on smart trigger
        skip_ai = not ai_decision["should_call_ai"]
    
    ai_confidence_threshold = ai_decision["ai_confidence_threshold"]
    
    rag_chunks = []
    
    # ============================================================================
    # STEP 5: AI-BASED ANALYSIS (Only if smart trigger says YES)
    # ============================================================================
    if skip_ai:
        # 🚀 COST OPTIMIZATION: Skip expensive AI models
        logger.info("⏭️  Skipping AI models - high risk already detected by heuristics")
        zero_shot_score = 0.0
        similarity_score = 0.0
        matching_templates = []
        
        # When AI is skipped, we don't dilute the score. The hybrid score is exactly the rule score.
        hybrid_score = rule_score
        hybrid_details = {
            "method": "heuristic_only",
            "rule_score": rule_score,
            "ai_score": 0.0,
            "zero_shot_score": 0.0,
            "similarity_score": 0.0,
            "hybrid_score": rule_score,
            "breakdown": {
                "rule_contribution": rule_score,
                "ai_contribution": 0.0,
                "confidence": "HIGH (Heuristics Conclusive)",
                "confidence_score": 1.0,
                "agreement": "N/A"
            }
        }
    else:
        logger.info("Running AI verification pipeline...")
        
        # New RAG LLM implementation
        try:
            logger.info("Retrieving threat intelligence context...")
            embedding = embed_query(processed_text)
            chunks = retrieve_chunks(embedding, limit=5)
            logger.info(f"[RAG] Retrieved {len(chunks)} evidence chunks")
            for idx, chunk in enumerate(chunks, 1):
                logger.info(json.dumps({
                    "rank": idx,
                    "documentId": chunk.get("documentId"),
                    "chunkIndex": chunk.get("chunkIndex", -1),
                    "category": chunk.get("category"),
                    "similarity": round(chunk.get("score", 0.0), 3),
                    "sourceType": "government" # Assumed as per current dataset
                }))
            rag_chunks = chunks
            context = format_context(chunks)
            
            logger.info("Evaluating risk with RAG LLM...")
            llm_result = await evaluate_risk_with_llm(text, context)
            
            ai_score = llm_result.get("scam_probability", 0.0)
            llm_reasons = llm_result.get("reasons", [])
            llm_phrases = llm_result.get("suspicious_phrases", [])
            
            logger.info(f"LLM Reasoning completed. AI Score: {ai_score:.3f}")
        except Exception as e:
            logger.error(f"RAG LLM Pipeline failed: {e}")
            ai_score = 0.0
            llm_reasons = []
            llm_phrases = []
        
        logger.info("=" * 70)
        logger.info("STEP 6: HYBRID INTELLIGENCE MERGING")
        logger.info("=" * 70)
        
        # Calculate hybrid score
        hybrid_score, breakdown = calculate_hybrid_score(
            rule_score=rule_score,
            ai_score=ai_score,
            rule_weight=0.6,
            ai_weight=0.4
        )
        
        hybrid_details = {
            "method": "hybrid_60_40_rag",
            "rule_score": rule_score,
            "ai_score": ai_score,
            "zero_shot_score": ai_score,
            "similarity_score": ai_score,
            "hybrid_score": hybrid_score,
            "breakdown": {
                "rule_contribution": breakdown.rule_contribution,
                "ai_contribution": breakdown.ai_contribution,
                "confidence": breakdown.confidence_level,
                "confidence_score": breakdown.confidence_score,
                "agreement": breakdown.agreement
            }
        }

    
    final_score = hybrid_score
    logger.info(f"✓ Final Score Resolved: {final_score:.3f}")
    if not skip_ai:
        logger.info(f"  Rule-based (60%): {rule_score:.2f} → contributes {hybrid_details['breakdown']['rule_contribution']:.2f}")
        logger.info(f"  AI Blend (40%): {hybrid_details['ai_score']:.2f} → contributes {hybrid_details['breakdown']['ai_contribution']:.2f}")
        logger.info(f"  Confidence: {hybrid_details['breakdown']['confidence']}")
        logger.info(f"  Agreement: {hybrid_details['breakdown']['agreement']}")
    else:
        logger.info("  Bypassed hybrid blending - heuristic score used directly")
    
    # ============================================================================
    # STEP 7: RISK LEVEL DETERMINATION
    # ============================================================================
    risk_level = calculate_risk_level(final_score)
    
    # ============================================================================
    # STEP 8: EXPLANATION GENERATION
    # ============================================================================
    reasons = generate_reasons(suspicious_phrases, reason_overrides)
    
    # Add semantic similarity reasons if templates matched
    if not skip_ai:
        if llm_reasons:
            reasons.extend(llm_reasons)
        if llm_phrases:
            for phrase in llm_phrases:
                if phrase not in suspicious_phrases:
                    suspicious_phrases.append(phrase)
    
    # ============================================================================
    # RETURN COMPREHENSIVE ANALYSIS RESULT
    # ============================================================================
    logger.info("[Risk] Final assessment generated")
    return {
        # Primary outputs
        "scam_probability": round(final_score, 2),
        "risk_level": risk_level,
        "suspicious_phrases": suspicious_phrases,
        "reasons": reasons,
        
        # Heuristic score (0-100 scale)
        "heuristic_score": heuristic_score,
        "heuristic_flag": heuristic_flag,
        "ai_models_used": not skip_ai,  # Transparency: was AI used?
        
        # STEP 4: Conditional AI trigger information
        "text_complexity": round(text_complexity, 2),
        "heuristic_confidence": round(heuristic_confidence, 2),
        "ai_decision_reason": ai_decision["reason"],
        
        # STEP 6: Hybrid Intelligence Details
        "hybrid_intelligence": {
            "method": "hybrid_60_40",  # 60% rule, 40% AI
            "formula": "finalScore = (ruleScore * 0.6) + (aiScore * 0.4)",
            "rule_based_score": round(hybrid_details['rule_score'], 3),
            "ai_score": round(hybrid_details['ai_score'], 3),
            "rule_weight": 0.6,
            "ai_weight": 0.4,
            "rule_contribution": round(hybrid_details['breakdown']['rule_contribution'], 3),
            "ai_contribution": round(hybrid_details['breakdown']['ai_contribution'], 3),
            "confidence_level": hybrid_details['breakdown']['confidence'],
            "confidence_score": round(hybrid_details['breakdown']['confidence_score'], 2),
            "agreement": hybrid_details['breakdown']['agreement'],
        },
        
        # Optional detailed diagnostics for clients that need score breakdowns
        "component_scores": {
            "rule_score": round(rule_score, 3),
            "zero_shot_score": round(hybrid_details.get("zero_shot_score", 0.0), 3),
            "similarity_score": round(hybrid_details.get("similarity_score", 0.0), 3),
            "final_hybrid_score": round(final_score, 3),
            "ai_models_used": not skip_ai,
        },
        "phrase_details": {
            "detected_count": len(suspicious_phrases),
            "scores": phrase_scores,
            "matching_templates_count": 0,
            "matching_templates": [],
        },
        "rag_evidence": rag_chunks,
    }


def detect_scam(text: str) -> Dict:
    """Synchronous wrapper for compatibility with non-async callers."""
    try:
        return asyncio.run(analyze_job_scam(text))
    except RuntimeError:
        # Fallback when called from a context with an active event loop.
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

        if loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as executor:
                future = executor.submit(lambda: asyncio.run(analyze_job_scam(text)))
                return future.result()

        return loop.run_until_complete(analyze_job_scam(text))
    
# Async version for direct use in FastAPI
async def detect_scam_async(text: str) -> Dict:
    """Async version of the scam detection function."""
    return await analyze_job_scam(text)
