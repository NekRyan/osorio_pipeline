from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from typing import Callable

from senado_viral.config import WATCH_INPUT_DIR, WATCH_PROCESSED_DIR

logger = logging.getLogger("senado_viral.watcher")

EXTENSIONES_VIGILADAS: set[str] = {".mp4", ".mov", ".mxf", ".mkv", ".avi", ".m4v"}


def archivo_esta_estable_y_desbloqueado(
    path: Path,
    intervalo_seg: float = 2.0,
    reintentos: int = 1,
) -> bool:
    """Verifica estabilidad de tamaño (2 lecturas iguales separadas por `intervalo_seg`)
    y liberación de file lock en Windows intentando `open(path, 'rb+')`.
    """
    target = Path(path)
    for _ in range(max(1, reintentos)):
        if not target.is_file():
            return False
        try:
            size_1 = target.stat().st_size
            if size_1 <= 0:
                time.sleep(intervalo_seg)
                continue
            time.sleep(intervalo_seg)
            if not target.is_file():
                return False
            size_2 = target.stat().st_size
            if size_1 != size_2:
                continue
            # Verificar liberación de bloqueo de escritura en Windows
            with target.open("rb+"):
                pass
            return True
        except OSError:
            continue
    return False


def esperar_archivo_listo(
    path: Path,
    intervalo_seg: float = 2.0,
    max_reintentos: int = 30,
) -> bool:
    """Espera hasta que el archivo termine de copiarse y libere el file lock."""
    return archivo_esta_estable_y_desbloqueado(
        path,
        intervalo_seg=intervalo_seg,
        reintentos=max_reintentos,
    )


def mover_a_processed(path: Path, processed_dir: Path | None = None) -> Path:
    """Mueve el archivo fuente original a `processed/` evitando sobrescribir."""
    dest_dir = Path(processed_dir) if processed_dir else WATCH_PROCESSED_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    destino = dest_dir / path.name
    if destino.exists():
        contador = 2
        while True:
            candidato = dest_dir / f"{path.stem}_v{contador}{path.suffix}"
            if not candidato.exists():
                destino = candidato
                break
            contador += 1
    shutil.move(str(path), str(destino))
    logger.info("Archivo movido a processed: %s", destino)
    return destino


def iniciar_watcher(
    input_dir: Path | None = None,
    processed_dir: Path | None = None,
    callback_procesar: Callable[[Path], int] | None = None,
    intervalo_estabilidad_seg: float = 2.0,
) -> None:
    """Inicia el worker watchdog sobre `WATCH_INPUT_DIR`."""
    from watchdog.events import FileSystemEvent, FileSystemEventHandler
    from watchdog.observers import Observer

    in_dir = Path(input_dir) if input_dir else WATCH_INPUT_DIR
    proc_dir = Path(processed_dir) if processed_dir else WATCH_PROCESSED_DIR
    in_dir.mkdir(parents=True, exist_ok=True)
    proc_dir.mkdir(parents=True, exist_ok=True)

    def _procesar_por_defecto(archivo: Path) -> int:
        from senado_viral.main import main as cli_main

        return cli_main(["--input", str(archivo)])

    handler_fn = callback_procesar or _procesar_por_defecto

    class _OsorioHandler(FileSystemEventHandler):
        def _atender(self, src_path: str) -> None:
            path = Path(src_path)
            if not path.is_file() or path.suffix.lower() not in EXTENSIONES_VIGILADAS:
                return
            logger.info("Detectado nuevo archivo: %s", path.name)
            if not esperar_archivo_listo(path, intervalo_seg=intervalo_estabilidad_seg):
                logger.warning("Archivo no estabilizado a tiempo, se omite: %s", path.name)
                return
            try:
                rc = handler_fn(path)
                if rc == 0:
                    mover_a_processed(path, processed_dir=proc_dir)
                else:
                    logger.error("Pipeline devolvió código %s para %s", rc, path.name)
            except Exception as exc:
                logger.exception("Error procesando %s: %s", path.name, exc)

        def on_created(self, event: FileSystemEvent) -> None:
            if not event.is_directory:
                self._atender(str(event.src_path))

        def on_moved(self, event: FileSystemEvent) -> None:
            if not event.is_directory and hasattr(event, "dest_path"):
                self._atender(str(event.dest_path))

    observer = Observer()
    observer.schedule(_OsorioHandler(), str(in_dir), recursive=False)
    observer.start()
    logger.info("Watcher activo en %s (processed -> %s)", in_dir, proc_dir)
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        logger.info("Deteniendo watcher...")
        observer.stop()
    observer.join()
