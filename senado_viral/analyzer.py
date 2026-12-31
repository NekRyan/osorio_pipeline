from __future__ import annotations

import hashlib
import json
import logging
import subprocess
import time
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types
from pydantic import BaseModel, Field, field_validator, model_validator
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from senado_viral.config import (
    ANCLAS_INEI_PATH,
    CACHE_DIR,
    FFMPEG_BIN,
    FFPROBE_BIN,
    MODEL_NAME,
    PROXIES_DIR,
    get_gemini_api_key,
)
from senado_viral.guardrails import (
    auditar_campos_clip,
    sanitizar_trazabilidad,
    validar_ticket_buzon,
)
from senado_viral.taxonomy import (
    FuncionSenado,
    ProvinciaPASC,
    RolToma,
    SerieEditorial,
    TipoPieza,
)
from senado_viral.vad_transcribe import (
    ajustar_bordes_a_silencio,
    detectar_segmentos_voz,
)

logger = logging.getLogger("senado_viral.analyzer")


class ArcoNarrativoPO(BaseModel):
    """Arco narrativo oficial de 5 pasos — Despacho Percy Osorio (2026–2031)."""

    gancho_documento: str = Field(
        default="",
        description="Paso 1: Gancho sustentado en documento, cifra oficial o hecho verificable.",
    )
    problema_ciudadano: str = Field(
        default="",
        description="Paso 2: Afectación concreta vivida por los vecinos de Pasco.",
    )
    responsable_legal: str = Field(
        default="",
        description="Paso 3: Entidad ejecutora competente (GORE, Ministerio, Municipio).",
    )
    accion_senador: str = Field(
        default="",
        description="Paso 4: Acción senatorial real (inspección, oficio, control político).",
    )
    compromiso_seguimiento: str = Field(
        default="",
        description="Paso 5: Plazo, tablero o próximo hito verificable de seguimiento.",
    )


class AlertaGuardrailItem(BaseModel):
    """Alerta estructurada emitida por los validadores deterministas v2."""

    regla: str
    severidad: str
    mensaje: str
    sugerencia: str = ""
    campo: str = ""


class ClipViral(BaseModel):
    """Segmento viral detectado con metadatos editoriales y de trazabilidad PASC."""

    id_clip: str = Field(..., description="Identificador secuencial, p. ej. clip_01.")
    inicio_seg: float = Field(..., ge=0.0, description="Tiempo de inicio en segundos.")
    fin_seg: float = Field(..., ge=0.0, description="Tiempo de fin en segundos.")
    titulo_gancho: str = Field(..., description="Gancho editorial respetando verbos de fiscalización.")
    texto_tercio_superior: str = Field(
        default="",
        description="Frase corta (máx. 8 palabras) para el tercio superior del reel.",
    )
    transcripcion: str = Field(
        default="",
        description="Transcripción fiel del audio en el segmento para subtítulos SRT.",
    )
    subtitulos_srt: str = Field(
        default="",
        description=(
            "Subtítulos SRT dinámicos para video vertical 9:16 (1080x1920) divididos en "
            "múltiples cues cortos: máximo 3 a 5 palabras (~28-34 caracteres por línea, "
            "máx. 1-2 líneas), duración de 1.2s a 2.8s por cue, iniciando en 00:00:00,000, "
            "cortando preferentemente en pausas naturales, comas y puntos, y respetando "
            "estrictamente toda la ortografía en español (tildes, comas, puntos, ¿?, ¡!)."
        ),
    )
    rol_toma: RolToma = Field(..., description="Rol audiovisual del segmento.")
    funcion_senado: FuncionSenado = Field(
        default=FuncionSenado.CONTROL_POLITICO,
        description="Función constitucional del Senado Bicameral asociada al clip.",
    )
    serie_sugerida: SerieEditorial = Field(..., description="Serie oficial del despacho.")
    provincia_foco: ProvinciaPASC = Field(..., description="Provincia PASC principal del clip.")
    interlocutor: str = Field(
        ...,
        description="Senador, alcalde, dirigente, vecino o plano documental.",
    )
    arco_narrativo: ArcoNarrativoPO = Field(
        default_factory=ArcoNarrativoPO,
        description="Estructura narrativa oficial de 5 pasos PO.",
    )
    requiere_broll_apoyo: bool = Field(
        default=True,
        description="Si necesita inserción de B-roll o infografía.",
    )
    prompt_broll_en: str = Field(
        default="",
        description="Prompt en inglés para generar/buscar B-roll de apoyo sin rostros identificables.",
    )
    folio_o_fuente_mencionada: str = Field(
        default="",
        description="SE@CE, INEI, Contraloría, oficio o acta citada.",
    )
    expediente_pasc: str = Field(default="", description="Código de expediente PASC asociado.")
    ticket_buzon: str = Field(
        default="",
        description="Ticket de buzón ciudadano con formato TC-2026-XXX.",
    )
    aprobado_borrador: bool = Field(
        default=True,
        description="True si no presentó alertas de severidad ALTA en guardrails.",
    )
    hallazgos_guardrails: list[str] = Field(
        default_factory=list,
        description="Alertas legales/editoriales en texto plano detectadas automáticamente.",
    )
    alertas_guardrails: list[AlertaGuardrailItem] = Field(
        default_factory=list,
        description="Alertas estructuradas con regla, severidad y sugerencia.",
    )
    severidad_maxima: str = Field(
        default="NINGUNA",
        description="Severidad máxima entre alertas: NINGUNA, BAJA, MEDIA o ALTA.",
    )
    requiere_anonimizacion_premiere: bool = Field(
        default=False,
        description="True si se detectaron posibles datos personales (Ley N° 29733).",
    )
    es_contexto_crisis: bool = Field(
        default=False,
        description="True si el clip trata amenazas, suspensión o alertas de seguridad.",
    )
    plantilla_crisis_sugerida: str = Field(
        default="",
        description="Plantilla oficial sugerida cuando es_contexto_crisis=True.",
    )
    requiere_revision_humana: bool = Field(
        default=True,
        description="Siempre True: revisión humana obligatoria antes de publicar.",
    )

    @field_validator("ticket_buzon")
    @classmethod
    def _validar_ticket(cls, value: str) -> str:
        clean = value.strip()
        if clean and not validar_ticket_buzon(clean):
            raise ValueError(
                f"ticket_buzon inválido: {clean!r}. Se espera formato ^TC-2026-\\d{{3,}}$."
            )
        return clean

    @model_validator(mode="after")
    def _validar_rango(self) -> ClipViral:
        if self.fin_seg <= self.inicio_seg:
            raise ValueError("fin_seg debe ser mayor que inicio_seg.")
        return self


class AnalisisSesion(BaseModel):
    """Resultado consolidado del análisis de un video fuente."""

    archivo_fuente: str = Field(..., description="Ruta POSIX del video fuente original.")
    tipo_pieza: TipoPieza = Field(..., description="Tipo de pieza analizada.")
    funcion_senado: FuncionSenado = Field(default=FuncionSenado.CONTROL_POLITICO)
    duracion_seg: float = Field(default=0.0, ge=0.0)
    ancho_px: int = Field(default=0, ge=0)
    alto_px: int = Field(default=0, ge=0)
    fps_fuente: float = Field(default=30.0, ge=0.0)
    provincia_contexto: ProvinciaPASC = Field(default=ProvinciaPASC.PASCO)
    expediente_pasc: str = Field(default="")
    ticket_buzon: str = Field(default="")
    resumen_ejecutivo: str = Field(default="")
    modelo_utilizado: str = Field(default=MODEL_NAME)
    sha256_fuente: str = Field(default="")
    datos_inei_anclados: dict[str, Any] = Field(default_factory=dict)
    speech_segments: list[dict[str, float]] = Field(default_factory=list)
    clips: list[ClipViral] = Field(default_factory=list)
    hallazgos_globales: list[str] = Field(default_factory=list)
    requiere_revision_humana: bool = Field(default=True)

    @field_validator("ticket_buzon")
    @classmethod
    def _validar_ticket_sesion(cls, value: str) -> str:
        clean = value.strip()
        if clean and not validar_ticket_buzon(clean):
            raise ValueError(
                f"ticket_buzon inválido: {clean!r}. Se espera formato ^TC-2026-\\d{{3,}}$."
            )
        return clean


class _RespuestaGemini(BaseModel):
    """Esquema estructurado liviano devuelto por Gemini."""

    resumen_ejecutivo: str
    clips: list[ClipViral]


def cargar_anclas_inei(ruta: Path | None = None) -> dict[str, Any]:
    """Carga los datos oficiales del Compendio Estadístico 2025 del INEI."""
    target = Path(ruta) if ruta else ANCLAS_INEI_PATH
    if not target.is_file():
        return {}
    return json.loads(target.read_text(encoding="utf-8"))


def obtener_bloque_inei_provincia(provincia: ProvinciaPASC) -> dict[str, Any]:
    """Obtiene el bloque provincial anclado + comisión de referencia."""
    data = cargar_anclas_inei()
    if not data:
        return {}
    prov_data = data.get("provincias", {}).get(provincia.value, {})
    return {
        "fuente_oficial": data.get("fuente_oficial", "Compendio Estadístico 2025 — INEI"),
        "comision_referencia": data.get(
            "comision_referencia", "Comisión de Gestión del Estado y Contraloría"
        ),
        "provincia": provincia.value,
        "datos": prov_data,
    }


def calcular_sha256_archivo(video_path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    """Calcula el digest SHA-256 de un archivo de forma eficiente por bloques."""
    h = hashlib.sha256()
    with Path(video_path).open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _ruta_cache_analisis(sha256_fuente: str, tipo_pieza: TipoPieza, provincia: ProvinciaPASC) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    clave = f"{sha256_fuente[:16]}_{tipo_pieza.value}_{provincia.name.lower()}"
    return CACHE_DIR / f"analisis_{clave}.json"


def _parse_fps(rate_str: str) -> float:
    if not rate_str:
        return 30.0
    if "/" in rate_str:
        num_s, den_s = rate_str.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
            if den > 0:
                return round(num / den, 3)
        except ValueError:
            return 30.0
    try:
        val = float(rate_str)
        return round(val, 3) if val > 0 else 30.0
    except ValueError:
        return 30.0


def leer_metadata_ffprobe(video_path: Path) -> dict[str, Any]:
    """Lee duración, resolución y FPS de un video usando ffprobe."""
    if not FFPROBE_BIN:
        raise RuntimeError(
            "ffprobe no está disponible en PATH ni en FFPROBE_BIN. "
            "Instala FFmpeg (incluyendo ffprobe) para leer metadata del video."
        )

    cmd = [
        FFPROBE_BIN,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout or "{}")
    streams = data.get("streams", [])
    video_stream = next(
        (s for s in streams if s.get("codec_type") == "video"),
        {},
    )
    fmt = data.get("format", {})
    duracion = float(fmt.get("duration") or video_stream.get("duration") or 0.0)
    ancho = int(video_stream.get("width") or 0)
    alto = int(video_stream.get("height") or 0)
    fps = _parse_fps(
        str(video_stream.get("r_frame_rate") or video_stream.get("avg_frame_rate") or "30/1")
    )
    codec_video = str(video_stream.get("codec_name") or "").strip().lower()
    return {
        "duracion_seg": round(duracion, 3),
        "ancho_px": ancho,
        "alto_px": alto,
        "fps_fuente": fps,
        "codec_video": codec_video,
    }


PREMIERE_CONTENEDORES_NATIVOS: set[str] = {".mp4", ".mov", ".mxf"}
PREMIERE_CODECS_NATIVOS: set[str] = {"h264", "hevc", "h265", "prores", "dnxhd", "dnxhr"}


def advertir_compatibilidad_premiere(
    video_path: Path, metadata: dict[str, Any]
) -> str | None:
    """Advierte si el contenedor o códec no es óptimo/nativo para Premiere Pro (no bloquea)."""
    ext = video_path.suffix.lower()
    codec = str(metadata.get("codec_video") or "").strip().lower()
    motivos: list[str] = []

    if ext and ext not in PREMIERE_CONTENEDORES_NATIVOS:
        motivos.append(
            f"contenedor '{ext}' no nativo/óptimo (preferir .mp4, .mov o .mxf)"
        )
    if codec and codec not in PREMIERE_CODECS_NATIVOS:
        motivos.append(
            f"códec '{codec}' no óptimo (preferir H.264, HEVC o ProRes)"
        )

    if not motivos:
        return None

    aviso = (
        f"[WARN] Compatibilidad Premiere Pro para '{video_path.name}': "
        + "; ".join(motivos)
        + ". La corrida continúa sin bloquearse."
    )
    logger.warning(aviso)
    print(aviso)
    return aviso


def generar_proxy_ffmpeg(
    video_path: Path,
    proxies_dir: Path | None = None,
    sha256_fuente: str | None = None,
) -> Path:
    """Genera (o reutiliza por SHA-256) un proxy ligero: scale=-2:480, fps=1, AAC mono 48k."""
    if not FFMPEG_BIN:
        raise RuntimeError(
            "ffmpeg no está disponible en PATH ni en FFMPEG_BIN. "
            "Instala FFmpeg para generar proxies antes de subir a Gemini File API."
        )

    target_dir = proxies_dir or PROXIES_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    if sha256_fuente:
        digest = sha256_fuente[:12]
    else:
        stat = video_path.stat()
        firma = f"{video_path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|480p_1fps_aac48k"
        digest = hashlib.sha256(firma.encode("utf-8")).hexdigest()[:12]
    proxy_path = target_dir / f"{video_path.stem}_{digest}_proxy.mp4"

    if proxy_path.is_file() and proxy_path.stat().st_size > 0:
        logger.info("Reutilizando proxy en caché: %s", proxy_path.name)
        return proxy_path

    cmd = [
        FFMPEG_BIN,
        "-y",
        "-i",
        str(video_path),
        "-vf",
        "scale=-2:480,fps=1",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "28",
        "-c:a",
        "aac",
        "-ac",
        "1",
        "-ar",
        "48000",
        "-b:a",
        "64k",
        str(proxy_path),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return proxy_path


def construir_prompt_sistema(
    tipo_pieza: TipoPieza,
    provincia: ProvinciaPASC,
    expediente: str,
    ticket_buzon: str,
) -> str:
    """Construye el prompt editorial con anclas INEI 2025, arco de 5 pasos y reglas v2."""
    enfoque_por_pieza = {
        TipoPieza.SESION_PLENO: "Prioriza intervenciones legislativas, fundamentos técnicos y votaciones.",
        TipoPieza.SEMANA_REPRESENTACION: "Prioriza visitas de campo, actas de inspección y seguimiento de brechas.",
        TipoPieza.ENTREVISTA_ALCALDE: "Prioriza pedidos concretos del gobierno local, montos y plazos citados.",
        TipoPieza.TESTIMONIO_VECINAL: "Prioriza la necesidad cotidiana ciudadana y el tiempo de espera registrado.",
        TipoPieza.A_ROLL_SENADOR: "Prioriza explicaciones claras de ley, fiscalización y mensajes de seguimiento.",
        TipoPieza.B_ROLL_TERRITORIO: "Identifica planos documentales y entorno útil para montaje de apoyo.",
        TipoPieza.COBERTURA_CRISIS: "Prioriza hechos verificables, afectación y exigencia formal a autoridades.",
    }
    enfoque = enfoque_por_pieza.get(tipo_pieza, enfoque_por_pieza[TipoPieza.A_ROLL_SENADOR])

    bloque_inei = obtener_bloque_inei_provincia(provincia)
    resumen_inei = bloque_inei.get("datos", {}).get("resumen_prompt", "")
    comision_ref = bloque_inei.get(
        "comision_referencia", "Comisión de Gestión del Estado y Contraloría"
    )

    return (
        "Eres el editor jefe del despacho del Senador Percy Osorio (Senado 2026–2031, Pasco).\n"
        f"Comisión de referencia: {comision_ref}.\n"
        f"Tipo de pieza: {tipo_pieza.value}. {enfoque}\n"
        f"Provincia de contexto: {provincia.value}.\n"
        f"Ancla estadística oficial INEI 2025: {resumen_inei or 'Verificar Compendio Estadístico INEI 2025.'}\n"
        f"Expediente PASC: {expediente or 'No especificado'}.\n"
        f"Ticket buzón ciudadano: {ticket_buzon or 'No especificado'}.\n\n"
        "REGLAS EDITORIALES Y LEGALES INNEGOCIABLES:\n"
        "- NUNCA atribuyas ejecución de obra pública al Senador (GORE, Ministerios y Municipios ejecutan). "
        "Prohibido: 'logramos', 'hicimos realidad', 'conseguimos la obra', 'ya está aprobada la obra', "
        "'inauguramos', 'entregamos obra', 'construimos', 'ejecutamos', 'terminamos la obra', "
        "'conseguimos el presupuesto', 'llevamos agua'.\n"
        "- Usa verbos reales de función senatorial: 'Inspeccionamos', 'Exigimos formalmente', "
        "'Fiscalizamos', 'Se registró el compromiso', 'Solicitamos informe'.\n"
        "- NUNCA prejuzgues culpabilidad penal firme ni uses calificativos sin sentencia.\n"
        "- Asigna la serie OBRAS_BAJO_SEGUIMIENTO ÚNICAMENTE cuando el clip trate obras públicas, "
        "contratos o ejecución presupuestal.\n"
        "- Estructura cada clip con el arco narrativo PO de 5 pasos en `arco_narrativo`: "
        "gancho_documento, problema_ciudadano, responsable_legal, accion_senador, compromiso_seguimiento.\n"
        "- Asigna `funcion_senado` (FUNCION_LEGISLATIVA, CONTROL_POLITICO, ACUSACIONES_CONSTITUCIONALES, "
        "DESIGNACION_RATIFICACION, REPRESENTACION).\n"
        "- Para `subtitulos_srt`: múltiples cues cortos 9:16 (máx. 3-5 palabras / ~28-34 chars por línea, "
        "1.2s a 2.8s por cue, iniciando en 00:00:00,000, respetando tildes, comas, puntos, ¿?, ¡!).\n"
        "- No inventes `expediente_pasc` ni `ticket_buzon`.\n"
        "- Mantén requiere_revision_humana en true en todos los clips."
    )


@retry(
    reraise=True,
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=2, min=2, max=20),
    retry=retry_if_exception_type((Exception,)),
)
def _subir_archivo_con_reintento(client: genai.Client, path: Path) -> Any:
    return client.files.upload(file=str(path))


@retry(
    reraise=True,
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2, min=2, max=16),
    retry=retry_if_exception_type((Exception,)),
)
def _generar_analisis_con_reintento(
    client: genai.Client,
    contents: list[Any],
    config: types.GenerateContentConfig,
) -> Any:
    return client.models.generate_content(
        model=MODEL_NAME,
        contents=contents,
        config=config,
    )


def _esperar_archivo_activo(
    client: genai.Client,
    file_name: str,
    timeout_seg: int = 300,
    intervalo_seg: int = 5,
) -> Any:
    """Hace polling de Gemini File API hasta que el archivo pase de PROCESSING a ACTIVE o FAILED."""
    inicio = time.monotonic()
    while True:
        info = client.files.get(name=file_name)
        estado_obj = getattr(info, "state", None)
        estado = getattr(estado_obj, "name", str(estado_obj or "")).upper()

        if estado == "ACTIVE":
            return info
        if estado == "FAILED":
            raise RuntimeError(f"Gemini File API falló al procesar {file_name}.")
        if time.monotonic() - inicio > timeout_seg:
            raise TimeoutError(
                f"Timeout ({timeout_seg}s) esperando estado ACTIVE para {file_name} (último estado: {estado})."
            )
        time.sleep(intervalo_seg)


def aplicar_guardrails_sesion(analisis: AnalisisSesion) -> AnalisisSesion:
    """Ejecuta los 5 guardrails deterministas v2 sobre toda la sesión sin abortar el lote."""
    hallazgos_globales: list[str] = []

    res_resumen = auditar_campos_clip({"resumen_ejecutivo": analisis.resumen_ejecutivo})
    hallazgos_globales.extend(res_resumen.hallazgos)

    for clip in analisis.clips:
        campos = {
            "titulo_gancho": clip.titulo_gancho,
            "texto_tercio_superior": clip.texto_tercio_superior,
            "transcripcion": clip.transcripcion,
            "subtitulos_srt": clip.subtitulos_srt,
            "gancho_documento": clip.arco_narrativo.gancho_documento,
            "accion_senador": clip.arco_narrativo.accion_senador,
            "compromiso_seguimiento": clip.arco_narrativo.compromiso_seguimiento,
        }
        res = auditar_campos_clip(campos)
        clip.hallazgos_guardrails = res.hallazgos
        clip.alertas_guardrails = [
            AlertaGuardrailItem(**a.to_dict()) for a in res.alertas_guardrails
        ]
        clip.severidad_maxima = res.severidad_maxima
        clip.requiere_anonimizacion_premiere = res.requiere_anonimizacion_premiere
        clip.es_contexto_crisis = res.es_contexto_crisis
        clip.plantilla_crisis_sugerida = res.plantilla_crisis_sugerida
        clip.aprobado_borrador = res.aprobado_borrador
        clip.requiere_revision_humana = True
        for h in res.hallazgos:
            hallazgos_globales.append(f"{clip.id_clip}: {h}")

    analisis.hallazgos_globales = hallazgos_globales
    analisis.requiere_revision_humana = True
    return analisis


def analizar_video(
    video_path: Path,
    tipo_pieza: TipoPieza = TipoPieza.A_ROLL_SENADOR,
    provincia: ProvinciaPASC = ProvinciaPASC.PASCO,
    expediente_pasc: str = "",
    ticket_buzon: str = "",
    proxies_dir: Path | None = None,
    resume: bool = False,
) -> AnalisisSesion:
    """Ejecuta metadata, SHA-256, proxy, silencedetect, Gemini File API, snap de bordes y guardrails."""
    video_path = Path(video_path).resolve()
    if not video_path.is_file():
        raise FileNotFoundError(f"No se encontró el video de entrada: {video_path}")

    exp_cli, ticket_cli = sanitizar_trazabilidad(expediente_pasc, ticket_buzon)
    if ticket_buzon and not validar_ticket_buzon(ticket_buzon):
        raise ValueError(
            f"ticket_buzon inválido: {ticket_buzon!r}. Se espera ^TC-2026-\\d{{3,}}$."
        )

    sha256_fuente = calcular_sha256_archivo(video_path)
    cache_path = _ruta_cache_analisis(sha256_fuente, tipo_pieza, provincia)
    datos_inei = obtener_bloque_inei_provincia(provincia)

    if resume and cache_path.is_file():
        logger.info("Reanudando desde caché SHA-256: %s", cache_path.name)
        analisis_cache = AnalisisSesion.model_validate_json(
            cache_path.read_text(encoding="utf-8")
        )
        analisis_cache.expediente_pasc = exp_cli
        analisis_cache.ticket_buzon = ticket_cli
        for clip in analisis_cache.clips:
            clip.expediente_pasc = exp_cli
            clip.ticket_buzon = ticket_cli
        return aplicar_guardrails_sesion(analisis_cache)

    metadata = leer_metadata_ffprobe(video_path)
    advertir_compatibilidad_premiere(video_path, metadata)
    proxy_path = generar_proxy_ffmpeg(
        video_path,
        proxies_dir=proxies_dir,
        sha256_fuente=sha256_fuente,
    )

    segmentos_voz = detectar_segmentos_voz(proxy_path, metadata["duracion_seg"])

    client = genai.Client(api_key=get_gemini_api_key())
    uploaded_file: Any = None
    try:
        uploaded_file = _subir_archivo_con_reintento(client, proxy_path)
        uploaded_file = _esperar_archivo_activo(client, uploaded_file.name)

        prompt = construir_prompt_sistema(
            tipo_pieza=tipo_pieza,
            provincia=provincia,
            expediente=exp_cli,
            ticket_buzon=ticket_cli,
        )
        gen_config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=_RespuestaGemini,
            temperature=0.2,
        )
        response = _generar_analisis_con_reintento(
            client,
            contents=[uploaded_file, prompt],
            config=gen_config,
        )
        raw_text = (response.text or "").strip()
        if not raw_text:
            raise RuntimeError("Gemini devolvió una respuesta vacía.")

        parsed = _RespuestaGemini.model_validate_json(raw_text)
        # 5. Trazabilidad determinista: sobrescribir siempre desde CLI (o "")
        for idx, clip in enumerate(parsed.clips, start=1):
            if not clip.id_clip:
                clip.id_clip = f"clip_{idx:02d}"
            clip.expediente_pasc = exp_cli
            clip.ticket_buzon = ticket_cli
            clip.requiere_revision_humana = True
            if segmentos_voz:
                ini_adj, fin_adj = ajustar_bordes_a_silencio(
                    clip.inicio_seg,
                    clip.fin_seg,
                    segmentos_voz,
                    tolerancia_seg=0.6,
                    duracion_max_seg=metadata["duracion_seg"] or None,
                )
                clip.inicio_seg = ini_adj
                clip.fin_seg = fin_adj

        analisis = AnalisisSesion(
            archivo_fuente=video_path.as_posix(),
            tipo_pieza=tipo_pieza,
            duracion_seg=metadata["duracion_seg"],
            ancho_px=metadata["ancho_px"],
            alto_px=metadata["alto_px"],
            fps_fuente=metadata["fps_fuente"],
            provincia_contexto=provincia,
            expediente_pasc=exp_cli,
            ticket_buzon=ticket_cli,
            resumen_ejecutivo=parsed.resumen_ejecutivo,
            modelo_utilizado=MODEL_NAME,
            sha256_fuente=sha256_fuente,
            datos_inei_anclados=datos_inei,
            speech_segments=segmentos_voz,
            clips=parsed.clips,
            requiere_revision_humana=True,
        )
        analisis = aplicar_guardrails_sesion(analisis)
        cache_path.write_text(analisis.model_dump_json(indent=2), encoding="utf-8")
        return analisis
    finally:
        if uploaded_file is not None and getattr(uploaded_file, "name", None):
            try:
                client.files.delete(name=uploaded_file.name)
            except Exception:
                pass
