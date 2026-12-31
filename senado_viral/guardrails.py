from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# Patrones sobre texto normalizado (minúsculas, sin tildes, espacios colapsados)
PATRONES_VERBOS_PROHIBIDOS: list[tuple[str, str]] = [
    (r"\blogramos\b", "logramos"),
    (r"\bhicimos realidad\b", "hicimos realidad"),
    (r"\binauguramos\b", "inauguramos"),
    (r"\bentregamos\s+(la\s+)?obra\b", "entregamos obra"),
    (r"\bconstruimos\b", "construimos"),
    (r"\bejecutamos\b", "ejecutamos"),
    (r"\bterminamos\s+(la\s+)?obra\b", "terminamos la obra"),
    (r"\bconseguimos\s+el\s+presupuesto\b", "conseguimos el presupuesto"),
    (r"\bllevamos\s+agua\b", "llevamos agua"),
]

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

TICKET_BUZON_REGEX = re.compile(r"^TC-2026-\d{3,}$")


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


@dataclass
class ResultadoAuditoria:
    aprobado_borrador: bool
    hallazgos: list[str] = field(default_factory=list)
    requiere_revision_humana: bool = True


def auditar_texto_editorial(texto: str) -> ResultadoAuditoria:
    """Audita un texto editorial frente a reglas de competencia y no prejuzgamiento."""
    normalizado = normalizar_texto(texto)
    hallazgos: list[str] = []

    for patron, etiqueta in PATRONES_VERBOS_PROHIBIDOS:
        if re.search(patron, normalizado):
            hallazgos.append(
                f"Verbo de ejecución indebida detectado: '{etiqueta}'. "
                f"Sugerencia: {VERBOS_RECOMENDADOS}."
            )

    for patron, etiqueta in PATRONES_PREJUZGAMIENTO:
        if re.search(patron, normalizado):
            hallazgos.append(
                f"Imputación penal o calificativo sin sentencia firme: '{etiqueta}'."
            )

    return ResultadoAuditoria(
        aprobado_borrador=len(hallazgos) == 0,
        hallazgos=hallazgos,
        requiere_revision_humana=True,
    )


def auditar_campos_clip(
    campos: dict[str, str],
) -> ResultadoAuditoria:
    """Audita múltiples campos textuales de un clip y consolida hallazgos."""
    hallazgos: list[str] = []
    for nombre_campo, valor in campos.items():
        if not valor:
            continue
        resultado = auditar_texto_editorial(valor)
        for h in resultado.hallazgos:
            hallazgos.append(f"[{nombre_campo}] {h}")

    return ResultadoAuditoria(
        aprobado_borrador=len(hallazgos) == 0,
        hallazgos=hallazgos,
        requiere_revision_humana=True,
    )
