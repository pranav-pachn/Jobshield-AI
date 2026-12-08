import logging
import os

try:
    import psutil
except ImportError:  # pragma: no cover - local dev without psutil installed
    psutil = None

logger = logging.getLogger(__name__)
_process = psutil.Process(os.getpid()) if psutil is not None else None


def log_memory(stage: str) -> None:
    """Log current Python process RSS and VMS memory usage for deployment diagnostics."""
    if _process is None:
        logger.info("[MEMORY] stage=%s rss=unavailable (psutil not installed)", stage)
        return

    memory = _process.memory_info()
    logger.info(
        "[MEMORY] stage=%s rss=%.2f MB vms=%.2f MB",
        stage,
        memory.rss / (1024 * 1024),
        memory.vms / (1024 * 1024),
    )
