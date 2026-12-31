from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path
from typing import Any

from senado_viral.config import FFMPEG_BIN

logger = logging.getLogger("senado_viral.vad")

_SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9.]+)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9.]+)")


def parsear_silencedetect_stderr(
    stderr_text: str,
    duracion_total_seg: float,
) -> list[dict[str, float]]:
    """Convierte la salida de `ffmpeg -af silencedetect` en segmentos de voz activos."""
    silencios: list[tuple[float, float]] = []
    inicio_silencio: float | None = None

    for linea in (stderr_text or "").splitlines():
        m_ini = _SILENCE_START_RE.search(linea)
        if m_ini:
            try:
                inicio_silencio = max(0.0, float(m_ini.group(1)))
            except ValueError:
                inicio_silencio = None
            continue
        m_fin = _SILENCE_END_RE.search(linea)
        if m_fin and inicio_silencio is not None:
            try:
                fin_silencio = max(inicio_silencio, float(m_fin.group(1)))
            except ValueError:
                fin_silencio = inicio_silencio
            silencios.append((inicio_silencio, fin_silencio))
            inicio_silencio = None

    if inicio_silencio is not None and duracion_total_seg > inicio_silencio:
        silencios.append((inicio_silencio, duracion_total_seg))

    if duracion_total_seg <= 0:
        return []

    if not silencios:
        return [{"inicio_seg": 0.0, "fin_seg": round(duracion_total_seg, 3)}]

    segmentos_voz: list[dict[str, float]] = []
    cursor = 0.0
    for s_ini, s_fin in sorted(silencios):
        s_ini_clamped = max(0.0, min(duracion_total_seg, s_ini))
        s_fin_clamped = max(s_ini_clamped, min(duracion_total_seg, s_fin))
        if s_ini_clamped - cursor >= 0.15:
            segmentos_voz.append(
                {
                    "inicio_seg": round(cursor, 3),
                    "fin_seg": round(s_ini_clamped, 3),
                }
            )
        cursor = max(cursor, s_fin_clamped)

    if duracion_total_seg - cursor >= 0.15:
        segmentos_voz.append(
            {
                "inicio_seg": round(cursor, 3),
                "fin_seg": round(duracion_total_seg, 3),
            }
        )

    return segmentos_voz


def detectar_segmentos_voz(
    media_path: Path,
    duracion_total_seg: float,
    noise_db: str = "-35dB",
    min_silencio_seg: float = 0.4,
) -> list[dict[str, float]]:
    """Ejecuta FFmpeg silencedetect (sin Whisper/Torch) para obtener tramos de voz."""
    if not FFMPEG_BIN:
        logger.warning("FFMPEG_BIN no disponible; se omite detección de silencios.")
        return []

    media_path = Path(media_path)
    if not media_path.is_file():
        return []

    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-i",
        str(media_path),
        "-vn",
        "-af",
        f"silencedetect=noise={noise_db}:d={min_silencio_seg}",
        "-f",
        "null",
        "-",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        logger.warning(
            "silencedetect devolvió código %s para %s", result.returncode, media_path.name
        )
        return []

    return parsear_silencedetect_stderr(result.stderr or "", duracion_total_seg)


def exportar_speech_segments(
    segmentos_voz: list[dict[str, float]],
    destino: Path,
    archivo_fuente: str = "",
) -> Path:
    """Exporta `03_Metadata/speech_segments.json`."""
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "metodo": "ffmpeg_silencedetect",
        "archivo_fuente": archivo_fuente,
        "total_segmentos": len(segmentos_voz),
        "segmentos": segmentos_voz,
    }
    destino.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return destino


def ajustar_bordes_a_silencio(
    inicio: float,
    fin: float,
    segmentos_voz: list[dict[str, float]],
    tolerancia_seg: float = 0.6,
    duracion_max_seg: float | None = None,
) -> tuple[float, float]:
    """Ajusta (snap) los bordes de corte a límites de voz/silencio sin truncar palabras.

    - Si `inicio` cae dentro de un segmento de voz y el inicio de ese segmento está
      a <= `tolerancia_seg`, retrocede `inicio` al inicio de la frase.
    - Si `fin` cae dentro de un segmento de voz y el fin de ese segmento está
      a <= `tolerancia_seg`, extiende `fin` al cierre de la frase.
    - Si `inicio` o `fin` están cerca de un borde de segmento fuera de él, hace snap
      dentro de `tolerancia_seg` sin invertir el rango.
    """
    ini_out = max(0.0, float(inicio))
    fin_out = max(ini_out + 0.1, float(fin))
    if not segmentos_voz:
        if duracion_max_seg is not None:
            fin_out = min(fin_out, max(ini_out + 0.1, duracion_max_seg))
        return round(ini_out, 3), round(fin_out, 3)

    tol = max(0.0, float(tolerancia_seg))

    # Ajustar inicio
    for seg in segmentos_voz:
        s_ini = float(seg["inicio_seg"])
        s_fin = float(seg["fin_seg"])
        if s_ini <= ini_out <= s_fin:
            if (ini_out - s_ini) <= tol:
                ini_out = s_ini
            break
    else:
        candidatos_ini = [
            float(seg["inicio_seg"])
            for seg in segmentos_voz
            if abs(float(seg["inicio_seg"]) - ini_out) <= tol
        ]
        if candidatos_ini:
            ini_out = min(candidatos_ini, key=lambda v: abs(v - ini_out))

    # Ajustar fin
    for seg in segmentos_voz:
        s_ini = float(seg["inicio_seg"])
        s_fin = float(seg["fin_seg"])
        if s_ini <= fin_out <= s_fin:
            if (s_fin - fin_out) <= tol:
                fin_out = s_fin
            break
    else:
        candidatos_fin = [
            float(seg["fin_seg"])
            for seg in segmentos_voz
            if abs(float(seg["fin_seg"]) - fin_out) <= tol
        ]
        if candidatos_fin:
            fin_out = min(candidatos_fin, key=lambda v: abs(v - fin_out))

    if duracion_max_seg is not None:
        fin_out = min(fin_out, float(duracion_max_seg))
    if fin_out <= ini_out:
        fin_out = ini_out + 0.1
        if duracion_max_seg is not None and fin_out > duracion_max_seg:
            ini_out = max(0.0, duracion_max_seg - 0.1)
            fin_out = float(duracion_max_seg)

    return round(ini_out, 3), round(fin_out, 3)
