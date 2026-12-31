from __future__ import annotations

import subprocess
from pathlib import Path

from senado_viral.adobe_bridge import _parsear_cues_srt
from senado_viral.config import (
    FFMPEG_BIN,
    FPS,
    FUENTE_TITULOS,
    OUTPUT_DIR,
    PALETA_HEX,
    TARGET_HEIGHT,
    TARGET_WIDTH,
)

COLORES_ACTIVOS: dict[str, str] = {
    "rojo": PALETA_HEX["deep_red"],          # #D32213
    "evidencia": PALETA_HEX["verde_evidencia"],  # #1B7740
    "verde": PALETA_HEX["deep_green"],       # #1C2F24
}


def resolver_color_activo(color: str) -> str:
    """Resuelve un alias (rojo, evidencia, verde) o código HEX #RRGGBB."""
    limpio = (color or "").strip()
    if not limpio:
        return COLORES_ACTIVOS["rojo"]
    alias = COLORES_ACTIVOS.get(limpio.lower())
    if alias:
        return alias
    normalizado = limpio if limpio.startswith("#") else f"#{limpio}"
    val = normalizado[1:]
    if len(val) == 6 and all(c in "0123456789abcdefABCDEF" for c in val):
        return f"#{val.upper()}"
    opciones = ", ".join(COLORES_ACTIVOS.keys())
    raise ValueError(
        f"Color activo inválido: {color!r}. Usa un alias ({opciones}) o un HEX #RRGGBB."
    )


def hex_a_ass_bgr(hex_color: str, alpha: str = "00") -> str:
    """Convierte un color HEX (#RRGGBB) a formato BGR de ASS (&HAABBGGRR&)."""
    limpio = (hex_color or "").strip().lstrip("#")
    if len(limpio) != 6 or not all(c in "0123456789abcdefABCDEF" for c in limpio):
        raise ValueError(f"Color hexadecimal inválido para ASS: {hex_color!r}")
    alpha_clean = (alpha or "00").strip().upper()
    if len(alpha_clean) != 2 or not all(c in "0123456789ABCDEF" for c in alpha_clean):
        raise ValueError(f"Alpha inválido para ASS: {alpha!r}")
    rr = limpio[0:2].upper()
    gg = limpio[2:4].upper()
    bb = limpio[4:6].upper()
    return f"&H{alpha_clean}{bb}{gg}{rr}&"


def escapar_ruta_ffmpeg_ass(ruta: Path | str) -> str:
    """Escapa una ruta Windows/POSIX con espacios y ':' para el filtro ass=... de FFmpeg."""
    posix = str(Path(ruta).resolve()).replace("\\", "/")
    escaped = posix.replace(":", r"\:").replace("'", r"\'")
    return f"'{escaped}'"


def _segundos_a_ass(segundos: float) -> str:
    """Convierte segundos a formato de tiempo ASS H:MM:SS.cc (centésimas)."""
    total_cs = max(0, int(round(segundos * 100.0)))
    cs = total_cs % 100
    total_seg = total_cs // 100
    ss = total_seg % 60
    total_min = total_seg // 60
    mm = total_min % 60
    hh = total_min // 60
    return f"{hh}:{mm:02d}:{ss:02d}.{cs:02d}"


def _escapar_texto_ass(texto: str) -> str:
    return (
        (texto or "")
        .replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\r\n", r"\N")
        .replace("\n", r"\N")
    )


def construir_ass_karaoke(
    cues: list[tuple[float, float, str]],
    color_activo: str = "#D32213",
    width: int = TARGET_WIDTH,
    height: int = TARGET_HEIGHT,
) -> str:
    """Construye un archivo ASS vertical 1080x1920 con resaltado palabra por palabra."""
    hex_activo = resolver_color_activo(color_activo)
    base_ass = hex_a_ass_bgr(PALETA_HEX["off_white"], alpha="00")
    activo_ass = hex_a_ass_bgr(hex_activo, alpha="00")
    borde_ass = hex_a_ass_bgr(PALETA_HEX["deep_brown"], alpha="00")
    sombra_ass = hex_a_ass_bgr(PALETA_HEX["deep_brown"], alpha="66")

    # Estilo optimizado para vertical 9:16 (1080x1920) con zona segura inferior
    font_size = 76
    margin_v = 260
    margin_lr = 70
    outline_px = 5
    shadow_px = 2

    lineas: list[str] = [
        "[Script Info]",
        "Title: Subtitulos Dinamicos PO - Percy Osorio (2026-2031)",
        "ScriptType: v4.00+",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
            "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
            "MarginV, Encoding"
        ),
        (
            f"Style: PO_Karaoke,{FUENTE_TITULOS},{font_size},{base_ass},{activo_ass},"
            f"{borde_ass},{sombra_ass},-1,0,0,0,100,100,0,0,1,{outline_px},{shadow_px},"
            f"2,{margin_lr},{margin_lr},{margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    for t_ini, t_fin, texto in cues:
        palabras = [p for p in texto.strip().split(" ") if p]
        if not palabras or t_fin <= t_ini:
            continue

        dur_cue = t_fin - t_ini
        pesos = [max(1, len(p)) for p in palabras]
        suma_pesos = sum(pesos)
        cursor = t_ini

        # Cues individuales por palabra activa para máxima compatibilidad con libass
        for idx_activa, peso in enumerate(pesos):
            fin_palabra = t_fin if idx_activa == len(pesos) - 1 else cursor + dur_cue * (peso / suma_pesos)
            if fin_palabra <= cursor:
                fin_palabra = min(t_fin, cursor + 0.02)

            partes_texto: list[str] = []
            for idx_w, palabra in enumerate(palabras):
                esc = _escapar_texto_ass(palabra)
                if idx_w == idx_activa:
                    partes_texto.append(f"{{\\c{activo_ass}}}{esc}{{\\c{base_ass}}}")
                else:
                    partes_texto.append(esc)

            texto_evento = " ".join(partes_texto)
            lineas.append(
                f"Dialogue: 0,{_segundos_a_ass(cursor)},{_segundos_a_ass(fin_palabra)},"
                f"PO_Karaoke,,0,0,0,,{texto_evento}"
            )
            cursor = fin_palabra

    return "\n".join(lineas) + "\n"


def generar_ass_karaoke(
    srt_path: Path,
    destino_ass: Path,
    color_activo: str = "#D32213",
    width: int = TARGET_WIDTH,
    height: int = TARGET_HEIGHT,
) -> tuple[Path, float]:
    """Lee un archivo clip_0X.srt y genera output_viral/ass/clip_0X.ass."""
    srt_path = Path(srt_path)
    srt_texto = srt_path.read_text(encoding="utf-8")
    cues = _parsear_cues_srt(srt_texto, duracion_clip=1.0)
    duracion_total = max((fin for _, fin, _ in cues), default=1.0)

    destino_ass = Path(destino_ass)
    destino_ass.parent.mkdir(parents=True, exist_ok=True)
    contenido_ass = construir_ass_karaoke(
        cues,
        color_activo=color_activo,
        width=width,
        height=height,
    )
    destino_ass.write_text(contenido_ass, encoding="utf-8")
    return destino_ass, duracion_total


def renderizar_overlay_karaoke(
    ass_path: Path,
    destino_mov: Path,
    duracion_seg: float,
    fps: int = FPS,
    width: int = TARGET_WIDTH,
    height: int = TARGET_HEIGHT,
    codec: str = "qtrle",
) -> Path:
    """Renderiza con FFmpeg un overlay vertical transparente con canal alfa recto.

    Por defecto usa `qtrle` (Apple Animation, ARGB) que Adobe Premiere Pro detecta
    nativamente con canal alfa y pesa mucho menos para texto plano que ProRes 4444.
    """
    if not FFMPEG_BIN:
        raise RuntimeError(
            "ffmpeg no está disponible en PATH ni en FFMPEG_BIN. "
            "Instala FFmpeg para renderizar overlays transparentes .mov."
        )

    ass_path = Path(ass_path)
    destino_mov = Path(destino_mov)
    destino_mov.parent.mkdir(parents=True, exist_ok=True)

    codec_norm = (codec or "qtrle").strip().lower()
    dur_str = f"{max(0.5, float(duracion_seg)):.3f}"
    ruta_ass = escapar_ruta_ffmpeg_ass(ass_path)

    if codec_norm == "qtrle":
        filtro_ass = f"ass={ruta_ass}:alpha=1,format=argb"
        codec_args = ["-c:v", "qtrle", "-pix_fmt", "argb"]
    elif codec_norm in ("prores", "prores_ks", "prores4444"):
        filtro_ass = f"ass={ruta_ass}:alpha=1,format=yuva444p10le"
        codec_args = ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le"]
    else:
        raise ValueError(
            f"Códec no soportado para overlay karaoke: {codec!r}. Usa 'qtrle' o 'prores'."
        )

    cmd = [
        FFMPEG_BIN,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=black@0.0:s={width}x{height}:r={fps}:d={dur_str},format=rgba",
        "-vf",
        filtro_ass,
        "-an",
        *codec_args,
        str(destino_mov),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return destino_mov


def generar_karaoke_desde_srt(
    srt_path: Path,
    output_dir: Path | None = None,
    color_activo: str = "#D32213",
    render_overlay: bool = True,
    codec: str = "qtrle",
) -> dict[str, Path]:
    """Genera output_viral/ass/<stem>.ass y opcionalmente overlays/<stem>_subs.mov."""
    out = Path(output_dir) if output_dir else OUTPUT_DIR
    stem = Path(srt_path).stem
    ass_path, dur_total = generar_ass_karaoke(
        srt_path=Path(srt_path),
        destino_ass=out / "ass" / f"{stem}.ass",
        color_activo=color_activo,
    )
    resultado: dict[str, Path] = {"ass": ass_path}
    if render_overlay:
        mov_path = renderizar_overlay_karaoke(
            ass_path=ass_path,
            destino_mov=out / "overlays" / f"{stem}_subs.mov",
            duracion_seg=dur_total,
            codec=codec,
        )
        resultado["mov"] = mov_path
    return resultado
