from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from senado_viral.adobe_bridge import (
    exportar_artefactos_adobe,
)
from senado_viral.analyzer import (
    AnalisisSesion,
    ArcoNarrativoPO,
    ClipViral,
    aplicar_guardrails_sesion,
    calcular_sha256_archivo,
    generar_proxy_ffmpeg,
    leer_metadata_ffprobe,
    obtener_bloque_inei_provincia,
)
from senado_viral.guardrails import sanitizar_trazabilidad
from senado_viral.taxonomy import (
    FuncionSenado,
    ProvinciaPASC,
    RolToma,
    SerieEditorial,
    TipoPieza,
)
from senado_viral.vad_transcribe import (
    detectar_segmentos_voz,
    exportar_speech_segments,
)

logger = logging.getLogger("senado_viral.campo")

EXTENSIONES_MEDIA_CAMPO: set[str] = {".mp4", ".mov", ".mxf", ".mkv", ".avi", ".m4v"}


def clasificar_rol_toma_por_nombre(nombre_archivo: str) -> RolToma:
    """Clasifica un clip de campo en `RolToma` según palabras clave del nombre."""
    n = (nombre_archivo or "").lower()
    if any(k in n for k in ("doc", "oficio", "acta", "plano", "contrato", "evidencia", "folio", "seace")):
        return RolToma.EVIDENCIA_DOCUMENTAL
    if any(k in n for k in ("testimonio", "vecin", "ciudadan", "dirigente", "poblador")):
        return RolToma.TESTIMONIO_CIUDADANO
    if any(k in n for k in ("entrevista", "alcalde", "autoridad", "funcionar", "gerente", "director")):
        return RolToma.ENTREVISTA
    if any(k in n for k in ("broll", "b_roll", "b-roll", "obra", "dron", "drone", "ambiente", "apoyo")):
        return RolToma.B_ROLL_OBRA
    return RolToma.A_ROLL_SENADOR


def listar_archivos_media_campo(carpeta: Path) -> list[Path]:
    """Lista archivos multimedia ordenados dentro de una carpeta de campo."""
    carpeta = Path(carpeta)
    if not carpeta.is_dir():
        raise FileNotFoundError(f"No se encontró la carpeta de campo: {carpeta}")
    return sorted(
        p for p in carpeta.iterdir() if p.is_file() and p.suffix.lower() in EXTENSIONES_MEDIA_CAMPO
    )


def construir_guia_montaje_campo(
    tomas: list[dict[str, Any]],
    provincia: ProvinciaPASC,
    expediente_pasc: str = "",
) -> dict[str, Any]:
    """Mapea las tomas clasificadas al arco narrativo oficial de 5 pasos PO."""
    por_rol: dict[str, list[str]] = {
        RolToma.EVIDENCIA_DOCUMENTAL.value: [],
        RolToma.TESTIMONIO_CIUDADANO.value: [],
        RolToma.ENTREVISTA.value: [],
        RolToma.A_ROLL_SENADOR.value: [],
        RolToma.B_ROLL_OBRA.value: [],
    }
    for t in tomas:
        por_rol.setdefault(t["rol_toma"], []).append(t["archivo"])

    return {
        "schema_version": "1.0",
        "modo": "campo",
        "provincia": provincia.value,
        "expediente_pasc": expediente_pasc,
        "arco_narrativo_5_pasos": {
            "1_gancho_documento": {
                "roles_sugeridos": [RolToma.EVIDENCIA_DOCUMENTAL.value, RolToma.B_ROLL_OBRA.value],
                "archivos_asignados": (
                    por_rol.get(RolToma.EVIDENCIA_DOCUMENTAL.value, [])
                    or por_rol.get(RolToma.B_ROLL_OBRA.value, [])[:1]
                ),
            },
            "2_problema_ciudadano": {
                "roles_sugeridos": [RolToma.TESTIMONIO_CIUDADANO.value],
                "archivos_asignados": por_rol.get(RolToma.TESTIMONIO_CIUDADANO.value, []),
            },
            "3_responsable_legal": {
                "roles_sugeridos": [RolToma.ENTREVISTA.value, RolToma.EVIDENCIA_DOCUMENTAL.value],
                "archivos_asignados": por_rol.get(RolToma.ENTREVISTA.value, []),
            },
            "4_accion_senador": {
                "roles_sugeridos": [RolToma.A_ROLL_SENADOR.value],
                "archivos_asignados": por_rol.get(RolToma.A_ROLL_SENADOR.value, []),
            },
            "5_compromiso_seguimiento": {
                "roles_sugeridos": [RolToma.A_ROLL_SENADOR.value, RolToma.B_ROLL_OBRA.value],
                "archivos_asignados": por_rol.get(RolToma.B_ROLL_OBRA.value, []),
            },
        },
        "total_tomas": len(tomas),
        "tomas": tomas,
    }


def _crear_clip_campo(
    idx: int,
    archivo: Path,
    rol: RolToma,
    inicio_seg: float,
    fin_seg: float,
    provincia: ProvinciaPASC,
    exp_cli: str,
    ticket_cli: str,
) -> ClipViral:
    serie = (
        SerieEditorial.OBRAS_BAJO_SEGUIMIENTO
        if rol == RolToma.B_ROLL_OBRA
        else SerieEditorial.PERCY_EN_TERRITORIO
    )
    return ClipViral(
        id_clip=f"clip_{idx:02d}",
        inicio_seg=inicio_seg,
        fin_seg=max(inicio_seg + 0.5, fin_seg),
        titulo_gancho=f"[{rol.value}] {archivo.stem}",
        texto_tercio_superior=f"{provincia.value.upper()} — {rol.value}",
        transcripcion=f"Toma de campo clasificada automáticamente: {archivo.name}",
        rol_toma=rol,
        funcion_senado=FuncionSenado.REPRESENTACION,
        serie_sugerida=serie,
        provincia_foco=provincia,
        interlocutor=rol.value,
        arco_narrativo=ArcoNarrativoPO(
            gancho_documento="Revisar evidencia documental asignada en guia_montaje_campo.json",
            problema_ciudadano="Validar testimonio/contexto en campo",
            responsable_legal="Verificar entidad ejecutora competente (GORE / Ministerio / Municipio)",
            accion_senador="Inspeccionamos en semana de representación",
            compromiso_seguimiento="Registrar seguimiento en expediente PASC",
        ),
        expediente_pasc=exp_cli,
        ticket_buzon=ticket_cli,
        requiere_revision_humana=True,
    )


def procesar_carpeta_campo(
    carpeta_campo: Path,
    run_dir: Path,
    provincia: ProvinciaPASC = ProvinciaPASC.PASCO,
    expediente_pasc: str = "",
    ticket_buzon: str = "",
    tipo_pieza: TipoPieza = TipoPieza.SEMANA_REPRESENTACION,
    usar_ffprobe: bool = True,
    usar_vad: bool = True,
) -> dict[str, Path]:
    """Ingesta una carpeta multi-clip, clasifica por RolToma, aplica guardrails y exporta XML + guía."""
    exp_cli, ticket_cli = sanitizar_trazabilidad(expediente_pasc, ticket_buzon)
    archivos = listar_archivos_media_campo(carpeta_campo)
    if not archivos:
        raise ValueError(f"No se encontraron archivos multimedia en: {carpeta_campo}")

    tomas_info: list[dict[str, Any]] = []
    clips: list[ClipViral] = []
    segmentos_voz_global: list[dict[str, float]] = []
    cursor_seg = 0.0
    max_w, max_h, ref_fps = 1920, 1080, 30.0

    for idx, archivo in enumerate(archivos, start=1):
        rol = clasificar_rol_toma_por_nombre(archivo.name)
        sha256 = calcular_sha256_archivo(archivo)
        duracion = 10.0
        w, h, fps = 1920, 1080, 30.0
        segmentos_clip: list[dict[str, float]] = []

        if usar_ffprobe:
            try:
                meta = leer_metadata_ffprobe(archivo)
                duracion = max(0.5, float(meta.get("duracion_seg") or 10.0))
                w = int(meta.get("ancho_px") or 1920)
                h = int(meta.get("alto_px") or 1080)
                fps = float(meta.get("fps_fuente") or 30.0)
            except Exception as exc:
                logger.warning("ffprobe omitido para %s: %s", archivo.name, exc)

        if usar_vad:
            try:
                proxy = generar_proxy_ffmpeg(archivo, sha256_fuente=sha256)
                segmentos_clip = detectar_segmentos_voz(proxy, duracion)
            except Exception as exc:
                logger.warning("VAD omitido para %s: %s", archivo.name, exc)

        if idx == 1:
            max_w, max_h, ref_fps = w, h, fps

        inicio_seg = round(cursor_seg, 3)
        fin_seg = round(cursor_seg + duracion, 3)
        cursor_seg = fin_seg

        for seg in segmentos_clip:
            segmentos_voz_global.append(
                {
                    "inicio_seg": round(inicio_seg + seg["inicio_seg"], 3),
                    "fin_seg": round(inicio_seg + seg["fin_seg"], 3),
                }
            )

        clips.append(
            _crear_clip_campo(
                idx=idx,
                archivo=archivo,
                rol=rol,
                inicio_seg=inicio_seg,
                fin_seg=fin_seg,
                provincia=provincia,
                exp_cli=exp_cli,
                ticket_cli=ticket_cli,
            )
        )
        tomas_info.append(
            {
                "id_clip": f"clip_{idx:02d}",
                "archivo": archivo.name,
                "ruta": archivo.as_posix(),
                "sha256": sha256,
                "rol_toma": rol.value,
                "duracion_seg": round(duracion, 3),
                "inicio_secuencia_seg": inicio_seg,
                "fin_secuencia_seg": fin_seg,
                "segmentos_voz_count": len(segmentos_clip),
            }
        )

    analisis = AnalisisSesion(
        archivo_fuente=archivos[0].as_posix(),
        tipo_pieza=tipo_pieza,
        funcion_senado=FuncionSenado.REPRESENTACION,
        duracion_seg=round(cursor_seg, 3),
        ancho_px=max_w,
        alto_px=max_h,
        fps_fuente=ref_fps,
        provincia_contexto=provincia,
        expediente_pasc=exp_cli,
        ticket_buzon=ticket_cli,
        resumen_ejecutivo=(
            f"Ingesta en modo campo de {len(archivos)} toma(s) desde {carpeta_campo.name}."
        ),
        modelo_utilizado="modo_campo_determinista",
        sha256_fuente=tomas_info[0]["sha256"],
        datos_inei_anclados=obtener_bloque_inei_provincia(provincia),
        speech_segments=segmentos_voz_global,
        clips=clips,
        requiere_revision_humana=True,
    )
    analisis = aplicar_guardrails_sesion(analisis)

    artefactos = exportar_artefactos_adobe(analisis, output_dir=run_dir)
    if segmentos_voz_global and "speech_segments" not in artefactos:
        artefactos["speech_segments"] = exportar_speech_segments(
            segmentos_voz_global,
            Path(run_dir) / "03_Metadata" / "speech_segments.json",
            archivo_fuente=str(carpeta_campo),
        )

    guia = construir_guia_montaje_campo(tomas_info, provincia=provincia, expediente_pasc=exp_cli)
    ruta_guia = Path(run_dir) / "04_Broll" / "guia_montaje_campo.json"
    ruta_guia.parent.mkdir(parents=True, exist_ok=True)
    ruta_guia.write_text(json.dumps(guia, indent=2, ensure_ascii=False), encoding="utf-8")
    artefactos["guia_montaje_campo"] = ruta_guia
    return artefactos
