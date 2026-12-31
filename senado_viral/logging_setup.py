from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from senado_viral.adobe_bridge import sanitizar_slug_ruta

LOGGER_ROOT_NAME = "senado_viral"
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
CONSOLE_FORMAT = "%(levelname)-8s | %(name)s | %(message)s"


def configurar_logging(
    run_dir: Path | None = None,
    video_stem: str = "pipeline",
    level: int = logging.INFO,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 3,
) -> tuple[logging.Logger, Path | None]:
    """Configura logging con stdlib (sin dependencias externas).

    - StreamHandler limpio en stderr.
    - RotatingFileHandler en `<run_dir>/03_Metadata/logs/<video_stem>.log`
      con timestamp, nivel y módulo (cuando se proporciona `run_dir`).
    """
    logger = logging.getLogger(LOGGER_ROOT_NAME)
    logger.setLevel(level)
    logger.propagate = False

    # Cerrar y limpiar handlers previos para evitar duplicados entre corridas o tests
    for handler in list(logger.handlers):
        try:
            handler.close()
        except Exception:
            pass
        logger.removeHandler(handler)

    console_handler = logging.StreamHandler(stream=sys.stderr)
    console_handler.setLevel(level)
    console_handler.setFormatter(logging.Formatter(CONSOLE_FORMAT))
    logger.addHandler(console_handler)

    log_path: Path | None = None
    if run_dir is not None:
        logs_dir = Path(run_dir) / "03_Metadata" / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        slug = sanitizar_slug_ruta(video_stem, fallback="pipeline")
        log_path = logs_dir / f"{slug}.log"
        file_handler = RotatingFileHandler(
            filename=str(log_path),
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT))
        logger.addHandler(file_handler)

    return logger, log_path


def cerrar_logging() -> None:
    """Cierra y elimina handlers del logger del pipeline (útil en tests y Windows)."""
    logger = logging.getLogger(LOGGER_ROOT_NAME)
    for handler in list(logger.handlers):
        try:
            handler.flush()
            handler.close()
        except Exception:
            pass
        logger.removeHandler(handler)
