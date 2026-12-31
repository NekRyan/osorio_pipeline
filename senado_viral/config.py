from __future__ import annotations

import os
import shutil
from pathlib import Path

from dotenv import load_dotenv

# Raíz del proyecto anclada a este archivo
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
TEMPLATES_DIR: Path = PROJECT_ROOT / "templates"
DATA_DIR: Path = PROJECT_ROOT / "data"
ANCLAS_INEI_PATH: Path = DATA_DIR / "anclas_inei_pasco.json"
REFERENCIA_PREMIERE_XML: Path = TEMPLATES_DIR / "referencia_premiere.xml"
CACHE_DIR: Path = PROJECT_ROOT / ".cache"
PROXIES_DIR: Path = PROJECT_ROOT / "proxies"

# Cargar variables de entorno desde .env si existe (antes de leer OUTPUT_DIR)
ENV_PATH: Path = PROJECT_ROOT / ".env"
if ENV_PATH.exists():
    load_dotenv(dotenv_path=ENV_PATH)
else:
    load_dotenv()

DEFAULT_OUTPUT_DIR: Path = Path(r"D:\Works 2050\PO - Percy Osorio 2031\output_viral")
OUTPUT_DIR: Path = Path(os.getenv("OUTPUT_DIR", "").strip() or DEFAULT_OUTPUT_DIR)
SRT_DIR: Path = OUTPUT_DIR / "02_SRT"
WATCH_INPUT_DIR: Path = Path(
    os.getenv("WATCH_INPUT_DIR", "").strip() or (PROJECT_ROOT / "watch_input")
)
WATCH_PROCESSED_DIR: Path = Path(
    os.getenv("WATCH_PROCESSED_DIR", "").strip() or (PROJECT_ROOT / "watch_processed")
)

# Configuración de Gemini y video
MODEL_NAME: str = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
FPS: int = 30
TARGET_WIDTH: int = 1080
TARGET_HEIGHT: int = 1920

# Identidad visual oficial — Senador Percy Osorio (2026–2031)
PALETA_HEX: dict[str, str] = {
    "off_white": "#F8F7F3",
    "deep_brown": "#423626",
    "deep_red": "#D32213",
    "deep_green": "#1C2F24",
    "verde_evidencia": "#1B7740",
}


def hex_to_rgb_norm(hex_color: str) -> list[float]:
    """Convierte un color hexadecimal #RRGGBB a RGB normalizado [0.0..1.0]."""
    value = hex_color.strip().lstrip("#")
    if len(value) != 6:
        raise ValueError(f"Color hexadecimal inválido: {hex_color!r}")
    return [
        round(int(value[0:2], 16) / 255.0, 4),
        round(int(value[2:4], 16) / 255.0, 4),
        round(int(value[4:6], 16) / 255.0, 4),
    ]


PALETA_RGB: dict[str, list[float]] = {
    nombre: hex_to_rgb_norm(codigo) for nombre, codigo in PALETA_HEX.items()
}

FUENTE_TITULOS: str = "Roboto Condensed"
FUENTE_CUERPO: str = "Roboto"
FUENTE_TITULOS_POSTSCRIPT: str = "RobotoCondensed-Bold"
FUENTE_CUERPO_POSTSCRIPT: str = "Roboto-Regular"

# Bins oficiales en Adobe Premiere Pro
BINS_PREMIERE: dict[str, str] = {
    "a_roll": "01_A_Roll",
    "entrevistas": "02_Entrevistas",
    "b_roll": "03_B_Roll",
    "reels": "04_Reels_PO",
}


def detectar_binario(nombre: str, env_var: str) -> str | None:
    """Detecta un binario en variable de entorno o en PATH."""
    env_val = os.getenv(env_var, "").strip()
    if env_val:
        p = Path(env_val)
        if p.is_file():
            return str(p)
        resolved = shutil.which(env_val)
        if resolved:
            return resolved
    return shutil.which(nombre)


FFMPEG_BIN: str | None = detectar_binario("ffmpeg", "FFMPEG_BIN")
FFPROBE_BIN: str | None = detectar_binario("ffprobe", "FFPROBE_BIN")


def get_gemini_api_key() -> str:
    """Obtiene GEMINI_API_KEY del entorno o lanza un error claro."""
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY no está configurada. Defínela en el archivo .env "
            f"({ENV_PATH}) o como variable de entorno de Windows."
        )
    return key


def asegurar_directorios(output_dir: Path | None = None) -> tuple[Path, Path]:
    """Asegura la existencia de las carpetas de salida, SRT y proxies."""
    out = Path(output_dir) if output_dir else OUTPUT_DIR
    srt = out / "02_SRT"
    out.mkdir(parents=True, exist_ok=True)
    srt.mkdir(parents=True, exist_ok=True)
    PROXIES_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return out, srt
