from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from senado_viral.adobe_bridge import crear_carpeta_salida, exportar_artefactos_adobe
from senado_viral.analyzer import analizar_video
from senado_viral.config import OUTPUT_DIR
from senado_viral.guardrails import validar_ticket_buzon
from senado_viral.karaoke_po import (
    COLORES_ACTIVOS,
    generar_karaoke_desde_srt,
    resolver_color_activo,
)
from senado_viral.logging_setup import cerrar_logging, configurar_logging
from senado_viral.taxonomy import ProvinciaPASC, TipoPieza


def _parse_provincia(valor: str) -> ProvinciaPASC:
    normalizado = valor.strip().lower()
    for p in ProvinciaPASC:
        if normalizado in (p.name.lower(), p.value.lower()):
            return p
    opciones = ", ".join(p.value for p in ProvinciaPASC)
    raise argparse.ArgumentTypeError(
        f"Provincia inválida: {valor!r}. Opciones válidas: {opciones}"
    )


def _parse_tipo_pieza(valor: str) -> TipoPieza:
    normalizado = valor.strip().lower()
    for t in TipoPieza:
        if normalizado in (t.name.lower(), t.value.lower()):
            return t
    opciones = ", ".join(t.value for t in TipoPieza)
    raise argparse.ArgumentTypeError(
        f"Tipo de pieza inválido: {valor!r}. Opciones válidas: {opciones}"
    )


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="senado-viral",
        description=(
            "Osorio Pipeline (Senado 2026–2031): analiza videos de campo/sesión con "
            "Gemini 2.5 Pro, audita reglas editoriales y genera entregables para Adobe Premiere Pro."
        ),
    )
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="Ruta al archivo de video fuente (modo sesion) o carpeta multi-clip (modo campo).",
    )
    parser.add_argument(
        "--modo",
        choices=("sesion", "campo"),
        default="sesion",
        help="Modo de ejecución: 'sesion' (video único con Gemini) o 'campo' (carpeta multi-clip).",
    )
    parser.add_argument(
        "--output-dir",
        default=OUTPUT_DIR,
        type=Path,
        help=f"Carpeta base de salida (por defecto: {OUTPUT_DIR}).",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Sobrescribe la carpeta de salida si ya existe en la misma fecha (en vez de crear _v2, _v3).",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Reanuda desde caché SHA-256 sin repetir pasos ya completados ni gastar tokens de Gemini.",
    )
    parser.add_argument(
        "--tipo-pieza",
        default=TipoPieza.A_ROLL_SENADOR,
        type=_parse_tipo_pieza,
        help="Tipo de pieza editorial (ej. sesion_pleno, entrevista_alcalde, a_roll_senador).",
    )
    parser.add_argument(
        "--provincia",
        default=ProvinciaPASC.PASCO,
        type=_parse_provincia,
        help="Provincia PASC: Pasco, Oxapampa o Daniel Alcides Carrión (o DAC).",
    )
    parser.add_argument(
        "--expediente",
        default="",
        help="Código de expediente PASC para trazabilidad.",
    )
    parser.add_argument(
        "--ticket-buzon",
        default="",
        help="Ticket de buzón ciudadano con formato TC-2026-XXX.",
    )
    parser.add_argument(
        "--render-karaoke",
        action="store_true",
        help="Genera subtítulos dinámicos tipo karaoke (.ass + overlay transparente .mov ProRes 4444).",
    )
    parser.add_argument(
        "--color-activo",
        default="rojo",
        help=(
            "Color de palabra activa para karaoke: "
            f"rojo ({COLORES_ACTIVOS['rojo']}), evidencia ({COLORES_ACTIVOS['evidencia']}), "
            f"verde ({COLORES_ACTIVOS['verde']}) o HEX #RRGGBB."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = construir_parser()
    args = parser.parse_args(argv)

    if args.ticket_buzon and not validar_ticket_buzon(args.ticket_buzon):
        parser.error(
            f"--ticket-buzon inválido: {args.ticket_buzon!r}. Se espera ^TC-2026-\\d{{3,}}$."
        )

    if args.modo == "campo":
        from senado_viral.campo import procesar_carpeta_campo

        run_dir = crear_carpeta_salida(
            output_base=args.output_dir,
            video_path=args.input,
            expediente=args.expediente,
            overwrite=args.overwrite,
            render_karaoke=args.render_karaoke,
        )
        logger, log_path = configurar_logging(run_dir=run_dir, video_stem=args.input.name)
        t0 = time.monotonic()
        try:
            artefactos = procesar_carpeta_campo(
                carpeta_campo=args.input,
                run_dir=run_dir,
                provincia=args.provincia,
                expediente_pasc=args.expediente,
                ticket_buzon=args.ticket_buzon,
                tipo_pieza=args.tipo_pieza,
            )
            t_total = time.monotonic() - t0
            print("\n=== RESUMEN MODO CAMPO (AUDITORÍA HUMANA OBLIGATORIA) ===")
            print(f"Carpeta de salida    : {run_dir}")
            print(f"Tiempo total         : {t_total:.2f}s")
            for clave, valor in artefactos.items():
                if clave == "srt_count":
                    print(f"  - 02_SRT/*.srt: {valor} archivo(s)")
                else:
                    print(f"  - {clave}: {valor}")
            return 0
        finally:
            if log_path:
                logger.info("Log guardado en: %s", log_path)
            cerrar_logging()

    run_dir = crear_carpeta_salida(
        output_base=args.output_dir,
        video_path=args.input,
        expediente=args.expediente,
        overwrite=args.overwrite,
        render_karaoke=args.render_karaoke,
    )
    logger, log_path = configurar_logging(run_dir=run_dir, video_stem=args.input.stem)
    t0 = time.monotonic()
    logger.info("Analizando: %s", args.input)
    logger.info(
        "Pieza: %s | Provincia: %s | Expediente: %s | Ticket: %s | Resume: %s",
        args.tipo_pieza.value,
        args.provincia.value,
        args.expediente or "N/A",
        args.ticket_buzon or "N/A",
        args.resume,
    )

    try:
        analisis = analizar_video(
            video_path=args.input,
            tipo_pieza=args.tipo_pieza,
            provincia=args.provincia,
            expediente_pasc=args.expediente,
            ticket_buzon=args.ticket_buzon,
            resume=args.resume,
        )
        t_analisis = time.monotonic() - t0

        t1 = time.monotonic()
        artefactos = exportar_artefactos_adobe(analisis, output_dir=run_dir)
    finally:
        if log_path:
            logger.info("Log guardado en: %s", log_path)
        cerrar_logging()

    karaoke_generados: list[Path] = []
    if args.render_karaoke:
        color_hex = resolver_color_activo(args.color_activo)
        print(f"[INFO] Renderizando karaoke PO (color activo: {color_hex})...")
        srt_dir = run_dir / "02_SRT"
        karaoke_dir = run_dir / "05_Karaoke"
        for clip in analisis.clips:
            srt_name = clip.id_clip if clip.id_clip.endswith(".srt") else f"{clip.id_clip}.srt"
            srt_file = srt_dir / srt_name
            if srt_file.is_file():
                res_k = generar_karaoke_desde_srt(
                    srt_path=srt_file,
                    output_dir=karaoke_dir,
                    color_activo=color_hex,
                    render_overlay=True,
                )
                karaoke_generados.extend(res_k.values())

    t_export = time.monotonic() - t1
    t_total = time.monotonic() - t0

    clips_alerta = [c for c in analisis.clips if not c.aprobado_borrador]

    print("\n=== RESUMEN DE AUDITORÍA HUMANA OBLIGATORIA ===")
    print(f"Clips generados      : {len(analisis.clips)}")
    print(f"Clips con alertas    : {len(clips_alerta)}")
    print(f"Revisión humana      : {'OBLIGATORIA' if analisis.requiere_revision_humana else 'NO'}")
    print(f"Tiempo análisis      : {t_analisis:.2f}s")
    print(f"Tiempo exportación   : {t_export:.2f}s")
    print(f"Tiempo total         : {t_total:.2f}s")

    if analisis.hallazgos_globales:
        print("\nHallazgos detectados (no aborta el lote, revisar manualmente):")
        for h in analisis.hallazgos_globales:
            print(f"  - {h}")

    print("\nArtefactos exportados:")
    for clave, valor in artefactos.items():
        if clave == "srt_count":
            print(f"  - srt/*.srt: {valor} archivo(s)")
        else:
            print(f"  - {clave}: {valor}")
    for ruta_k in karaoke_generados:
        print(f"  - karaoke: {ruta_k}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
