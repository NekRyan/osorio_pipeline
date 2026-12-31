from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

# ==============================================================================
# Patrones sobre texto normalizado (minúsculas, sin tildes, espacios colapsados)
# ==============================================================================

# 1. Regla de Oro de Competencia + 2. Régimen de Verbos Reales
PATRONES_VERBOS_COMPETENCIA: list[tuple[str, str]] = [
    (r"\binauguramos\b", "inauguramos"),
    (r"\bentregamos\s+(la\s+)?obra\b", "entregamos obra"),
    (r"\bconstruimos\b", "construimos"),
    (r"\bejecutamos\b", "ejecutamos"),
    (r"\bterminamos\s+(la\s+)?obra\b", "terminamos la obra"),
    (r"\bconseguimos\s+el\s+presupuesto\b", "conseguimos el presupuesto"),
    (r"\bllevamos\s+agua\b", "llevamos agua"),
    (r"\bel\s+senado\s+(ejecuta|construye|inaugura|entrega\s+la\s+obra)\b", "atribución de ejecución al Senado"),
]

PATRONES_VERBOS_REALES: list[tuple[str, str]] = [
    (r"\blogramos\b", "logramos"),
    (r"\bhicimos realidad\b", "hicimos realidad"),
    (r"\bconseguimos\s+la\s+obra\b", "conseguimos la obra"),
    (r"\bya\s+esta\s+aprobada\s+la\s+obra\b", "ya está aprobada la obra"),
]

# Mantenido por compatibilidad con imports existentes
PATRONES_VERBOS_PROHIBIDOS: list[tuple[str, str]] = (
    PATRONES_VERBOS_REALES + PATRONES_VERBOS_COMPETENCIA
)

# Prejuzgamiento / imputación penal sin sentencia firme
PATRONES_PREJUZGAMIENTO: list[tuple[str, str]] = [
    (r"\bculpables?\s+de\s+corrupcion\b", "culpable de corrupción"),
    (r"\bladron(es|a|as)?\b", "ladrón"),
    (r"\bcorrupto(s|a|as)?\b", "corrupto"),
    (r"\bdelincuente(s)?\b", "delincuente"),
    (r"\bse\s+robo\b", "se robó"),
    (r"\bmalverso\b", "malversó"),
    (r"\benriquecimiento\s+ilicito\b", "enriquecimiento ilícito"),
]

PATRONES_PROHIBIDOS: list[tuple[str, str]] = (
    PATRONES_VERBOS_PROHIBIDOS + PATRONES_PREJUZGAMIENTO
)

VERBOS_RECOMENDADOS = (
    "Inspeccionamos, Exigimos formalmente, Fiscalizamos, "
    "Se registró el compromiso, Solicitamos informe"
)

# 3. Protección de Datos Personales (Ley N° 29733) — sobre texto original (preservando dígitos y +)
DNI_CONTEXTUAL_REGEX = re.compile(
    r"(?i)\b(?:dni|documento\s+de\s+identidad|n[°o.]?\s*dni)\s*[:#-]?\s*(\d{8})\b"
)
TELEFONO_PE_REGEX = re.compile(
    r"(?<!\d)(?:\+51[\s-]?)?(9\d{2}[\s-]?\d{3}[\s-]?\d{3})(?!\d)"
)
EMAIL_REGEX = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
DOMICILIO_REGEX = re.compile(
    r"(?i)\b(?:vivo\s+en|domicilio(?:\s+en)?|direcci[oó]n(?:\s+es)?|calle|av\.?|avenida|jr\.?|jir[oó]n|pasaje|mz\.?|manzana)\s+[A-Za-zÁÉÍÓÚáéíóúÑñ0-9°#.,\- ]{3,40}\d{1,5}\b"
)

# 4. Protocolo de Crisis / Seguridad
PLANTILLA_CRISIS_OFICIAL = (
    "SE SUSPENDE LA AUDIENCIA POR RAZONES DE SEGURIDAD. "
    "LA FISCALIZACIÓN NO SE DETIENE."
)
PATRONES_CRISIS_DISPARADOR: list[str] = [
    r"\bamenaza(s|do|ron)?\b",
    r"\bsuspende(n|mos)?\s+la\s+audiencia\b",
    r"\balerta\s+de\s+seguridad\b",
    r"\brazones\s+de\s+seguridad\b",
    r"\batentado\b",
    r"\bhostigamiento\b",
    r"\bagresi(on|ones)\b",
]
PATRONES_SENSACIONALISTAS: list[tuple[str, str]] = [
    (r"\bultimatum\b", "ultimátum"),
    (r"\bbomba\b", "bomba"),
    (r"\bescandalo\b", "escándalo"),
    (r"\bterror\b", "terror"),
    (r"\bbrutal\b", "brutal"),
    (r"\bimpactante\b", "impactante"),
    (r"\bculpa\s+de\b", "atribución de culpa sin investigación"),
]

# 5. Trazabilidad determinista
TICKET_BUZON_REGEX = re.compile(r"^TC-2026-\d{3,}$")
TICKET_BUZON_GENERAL_REGEX = re.compile(r"^TC-\d{4}-\d{3,}$")


def normalizar_texto(texto: str) -> str:
    """Normaliza texto a minúsculas, sin tildes/diacríticos y con espacios colapsados."""
    if not texto:
        return ""
    descompuesto = unicodedata.normalize("NFKD", texto)
    sin_tildes = "".join(
        ch for ch in descompuesto if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", sin_tildes).strip().lower()


def validar_ticket_buzon(ticket: str | None) -> bool:
    """Valida que el ticket de buzón cumpla el formato ^TC-2026-\\d{3,}$."""
    if not ticket:
        return False
    return bool(TICKET_BUZON_REGEX.match(ticket.strip()))


def sanitizar_trazabilidad(
    expediente_cli: str | None = "",
    ticket_cli: str | None = "",
) -> tuple[str, str]:
    """Devuelve únicamente valores deterministas provistos por CLI (o cadena vacía).

    Nunca permite que valores generados por el LLM sustituyan la trazabilidad oficial.
    """
    exp = (expediente_cli or "").strip()
    tkt = (ticket_cli or "").strip()
    if tkt and not TICKET_BUZON_GENERAL_REGEX.match(tkt):
        tkt = ""
    return exp, tkt


@dataclass
class AlertaGuardrail:
    regla: str
    severidad: str  # "ALTA" | "MEDIA" | "BAJA"
    mensaje: str
    sugerencia: str = ""
    campo: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "regla": self.regla,
            "severidad": self.severidad,
            "mensaje": self.mensaje,
            "sugerencia": self.sugerencia,
            "campo": self.campo,
        }


@dataclass
class ResultadoAuditoria:
    aprobado_borrador: bool
    hallazgos: list[str] = field(default_factory=list)
    alertas_guardrails: list[AlertaGuardrail] = field(default_factory=list)
    requiere_anonimizacion_premiere: bool = False
    es_contexto_crisis: bool = False
    plantilla_crisis_sugerida: str = ""
    severidad_maxima: str = "NINGUNA"
    requiere_revision_humana: bool = True


def _calcular_severidad_maxima(alertas: list[AlertaGuardrail]) -> str:
    if not alertas:
        return "NINGUNA"
    orden = {"ALTA": 3, "MEDIA": 2, "BAJA": 1}
    return max((a.severidad for a in alertas), key=lambda s: orden.get(s, 0))


def detectar_datos_personales_ley_29733(texto: str, campo: str = "") -> list[AlertaGuardrail]:
    """Detecta posibles datos personales (Ley N° 29733) en testimonios/subtítulos."""
    if not texto:
        return []
    alertas: list[AlertaGuardrail] = []

    if DNI_CONTEXTUAL_REGEX.search(texto):
        alertas.append(
            AlertaGuardrail(
                regla="LEY_29733_DATOS_PERSONALES",
                severidad="ALTA",
                mensaje="Posible número de DNI (8 dígitos contextualizado) detectado.",
                sugerencia="Anonimizar/enmascarar audio y subtítulo antes de publicar (requiere_anonimizacion_premiere).",
                campo=campo,
            )
        )
    if TELEFONO_PE_REGEX.search(texto):
        alertas.append(
            AlertaGuardrail(
                regla="LEY_29733_DATOS_PERSONALES",
                severidad="ALTA",
                mensaje="Posible teléfono peruano (+51 / 9XXXXXXXX) detectado.",
                sugerencia="Enmascarar número en Premiere Pro y editar el archivo .srt.",
                campo=campo,
            )
        )
    if EMAIL_REGEX.search(texto):
        alertas.append(
            AlertaGuardrail(
                regla="LEY_29733_DATOS_PERSONALES",
                severidad="ALTA",
                mensaje="Posible correo electrónico detectado.",
                sugerencia="Ocultar/redactar correo personal antes de publicar.",
                campo=campo,
            )
        )
    if DOMICILIO_REGEX.search(texto):
        alertas.append(
            AlertaGuardrail(
                regla="LEY_29733_DATOS_PERSONALES",
                severidad="MEDIA",
                mensaje="Posible dirección o domicilio exacto detectado.",
                sugerencia="Verificar y difuminar placa/dirección o recortar referencia exacta.",
                campo=campo,
            )
        )
    return alertas


def auditar_protocolo_crisis(texto: str, campo: str = "") -> tuple[bool, list[AlertaGuardrail]]:
    """Evalúa si el texto involucra amenazas/suspensión/seguridad y valida tono sobrio."""
    normalizado = normalizar_texto(texto)
    es_crisis = any(re.search(p, normalizado) for p in PATRONES_CRISIS_DISPARADOR)
    if not es_crisis:
        return False, []

    alertas: list[AlertaGuardrail] = []
    for patron, etiqueta in PATRONES_SENSACIONALISTAS:
        if re.search(patron, normalizado):
            alertas.append(
                AlertaGuardrail(
                    regla="PROTOCOLO_CRISIS_SEGURIDAD",
                    severidad="ALTA",
                    mensaje=f"Término sensacionalista o atribución de culpa en contexto de crisis: '{etiqueta}'.",
                    sugerencia=f"Usar tono sobrio y plantilla oficial: {PLANTILLA_CRISIS_OFICIAL}",
                    campo=campo,
                )
            )
    if not alertas:
        alertas.append(
            AlertaGuardrail(
                regla="PROTOCOLO_CRISIS_SEGURIDAD",
                severidad="MEDIA",
                mensaje="Contexto de crisis/seguridad detectado; verificar revisión legal prioritaria.",
                sugerencia=f"Plantilla oficial sugerida: {PLANTILLA_CRISIS_OFICIAL}",
                campo=campo,
            )
        )
    return True, alertas


def auditar_texto_editorial(
    texto: str,
    tiene_acto_oficial_adjunto: bool = False,
    campo: str = "",
) -> ResultadoAuditoria:
    """Audita un texto editorial con los 5 validadores deterministas v2."""
    normalizado = normalizar_texto(texto)
    hallazgos: list[str] = []
    alertas: list[AlertaGuardrail] = []

    # 1. Regla de Oro de Competencia
    for patron, etiqueta in PATRONES_VERBOS_COMPETENCIA:
        if re.search(patron, normalizado):
            msg = (
                f"Regla de competencia: verbo/frase de ejecución indebida '{etiqueta}'. "
                "GORE, Ministerios y Municipios ejecutan; el Senado fiscaliza y legisla."
            )
            hallazgos.append(f"{msg} Sugerencia: {VERBOS_RECOMENDADOS}.")
            alertas.append(
                AlertaGuardrail(
                    regla="COMPETENCIA_SENADO",
                    severidad="ALTA",
                    mensaje=msg,
                    sugerencia=VERBOS_RECOMENDADOS,
                    campo=campo,
                )
            )

    # 2. Régimen de Verbos Reales (salvo acto oficial adjunto)
    if not tiene_acto_oficial_adjunto:
        for patron, etiqueta in PATRONES_VERBOS_REALES:
            if re.search(patron, normalizado):
                msg = (
                    f"Verbo de ejecución indebida detectado: '{etiqueta}' sin acto oficial adjunto. "
                    f"Sugerencia: {VERBOS_RECOMENDADOS}."
                )
                hallazgos.append(msg)
                alertas.append(
                    AlertaGuardrail(
                        regla="VERBOS_REALES",
                        severidad="ALTA",
                        mensaje=msg,
                        sugerencia=VERBOS_RECOMENDADOS,
                        campo=campo,
                    )
                )

    # Prejuzgamiento / imputación penal sin sentencia firme
    for patron, etiqueta in PATRONES_PREJUZGAMIENTO:
        if re.search(patron, normalizado):
            msg = f"Imputación penal o calificativo sin sentencia firme: '{etiqueta}'."
            hallazgos.append(msg)
            alertas.append(
                AlertaGuardrail(
                    regla="NO_PREJUZGAMIENTO",
                    severidad="ALTA",
                    mensaje=msg,
                    sugerencia="Describir hechos verificables y estado oficial del caso.",
                    campo=campo,
                )
            )

    # 3. Protección de Datos Personales (Ley N° 29733)
    alertas_pii = detectar_datos_personales_ley_29733(texto, campo=campo)
    for a in alertas_pii:
        hallazgos.append(f"[Ley N° 29733] {a.mensaje} {a.sugerencia}")
        alertas.append(a)

    # 4. Protocolo de Crisis / Seguridad
    es_crisis, alertas_crisis = auditar_protocolo_crisis(texto, campo=campo)
    for a in alertas_crisis:
        hallazgos.append(f"[Crisis/Seguridad] {a.mensaje}")
        alertas.append(a)

    aprobado = not any(a.severidad == "ALTA" for a in alertas)
    return ResultadoAuditoria(
        aprobado_borrador=aprobado,
        hallazgos=hallazgos,
        alertas_guardrails=alertas,
        requiere_anonimizacion_premiere=len(alertas_pii) > 0,
        es_contexto_crisis=es_crisis,
        plantilla_crisis_sugerida=PLANTILLA_CRISIS_OFICIAL if es_crisis else "",
        severidad_maxima=_calcular_severidad_maxima(alertas),
        requiere_revision_humana=True,
    )


def auditar_campos_clip(
    campos: dict[str, str],
    tiene_acto_oficial_adjunto: bool = False,
) -> ResultadoAuditoria:
    """Audita múltiples campos textuales de un clip y consolida hallazgos y alertas."""
    hallazgos: list[str] = []
    alertas: list[AlertaGuardrail] = []
    requiere_anon = False
    es_crisis = False

    for nombre_campo, valor in campos.items():
        if not valor:
            continue
        resultado = auditar_texto_editorial(
            valor,
            tiene_acto_oficial_adjunto=tiene_acto_oficial_adjunto,
            campo=nombre_campo,
        )
        for h in resultado.hallazgos:
            hallazgos.append(f"[{nombre_campo}] {h}")
        alertas.extend(resultado.alertas_guardrails)
        if resultado.requiere_anonimizacion_premiere:
            requiere_anon = True
        if resultado.es_contexto_crisis:
            es_crisis = True

    aprobado = not any(a.severidad == "ALTA" for a in alertas)
    return ResultadoAuditoria(
        aprobado_borrador=aprobado,
        hallazgos=hallazgos,
        alertas_guardrails=alertas,
        requiere_anonimizacion_premiere=requiere_anon,
        es_contexto_crisis=es_crisis,
        plantilla_crisis_sugerida=PLANTILLA_CRISIS_OFICIAL if es_crisis else "",
        severidad_maxima=_calcular_severidad_maxima(alertas),
        requiere_revision_humana=True,
    )
