from __future__ import annotations

import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from google.genai import types
from pydantic import ValidationError

from senado_viral.adobe_bridge import (
    construir_estilo_subtitulos_po,
    construir_xml_premiere,
    crear_carpeta_salida,
    exportar_artefactos_adobe,
    exportar_xml_premiere,
    generar_estilo_subtitulos_po,
    sanitizar_slug_ruta,
    segmentar_srt_dinamico,
)
from senado_viral.analyzer import (
    AnalisisSesion,
    ClipViral,
    _RespuestaGemini,
    advertir_compatibilidad_premiere,
    aplicar_guardrails_sesion,
)
from senado_viral.config import (
    BINS_PREMIERE,
    MODEL_NAME,
    PALETA_HEX,
    PALETA_RGB,
)
from senado_viral.guardrails import (
    auditar_texto_editorial,
    normalizar_texto,
    validar_ticket_buzon,
)
from senado_viral.karaoke_po import (
    COLORES_ACTIVOS,
    construir_ass_karaoke,
    escapar_ruta_ffmpeg_ass,
    hex_a_ass_bgr,
    resolver_color_activo,
)
from senado_viral.taxonomy import (
    ProvinciaPASC,
    RolToma,
    SerieEditorial,
    TipoPieza,
)


def _buscar_claves_prohibidas(obj: Any, prohibidas: set[str], ruta: str = "$") -> list[str]:
    encontradas: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in prohibidas:
                encontradas.append(f"{ruta}.{k}")
            encontradas.extend(_buscar_claves_prohibidas(v, prohibidas, f"{ruta}.{k}"))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            encontradas.extend(_buscar_claves_prohibidas(item, prohibidas, f"{ruta}[{idx}]"))
    return encontradas


class TestConfig(unittest.TestCase):
    def test_modelo_y_paleta(self) -> None:
        self.assertEqual(MODEL_NAME, "gemini-3.8-flash")
        self.assertEqual(
            set(PALETA_HEX.keys()),
            {"off_white", "deep_brown", "deep_red", "deep_green", "verde_evidencia"},
        )
        for rgb in PALETA_RGB.values():
            self.assertEqual(len(rgb), 3)
            for canal in rgb:
                self.assertGreaterEqual(canal, 0.0)
                self.assertLessEqual(canal, 1.0)

    def test_bins_premiere_oficiales(self) -> None:
        self.assertEqual(
            set(BINS_PREMIERE.values()),
            {"01_A_Roll", "02_Entrevistas", "03_B_Roll", "04_Reels_PO"},
        )


class TestGuardrails(unittest.TestCase):
    def test_normalizacion_tildes_y_espacios(self) -> None:
        self.assertEqual(
            normalizar_texto("  Enriquecimiento   Ilícito  "),
            "enriquecimiento ilicito",
        )

    def test_bloquea_verbos_ejecucion_indebida(self) -> None:
        casos = [
            "Logramos asfaltar la vía.",
            "Hicimos realidad el hospital.",
            "Inauguramos la posta médica.",
            "Entregamos la obra ayer.",
            "Entregamos obra en Pasco.",
            "Construimos tres colegios.",
            "Ejecutamos el presupuesto regional.",
            "Terminamos la obra en tiempo récord.",
            "Conseguimos el presupuesto para Oxapampa.",
            "Llevamos agua a cada distrito.",
        ]
        for frase in casos:
            res = auditar_texto_editorial(frase)
            self.assertFalse(res.aprobado_borrador, f"Debió bloquear: {frase}")
            self.assertTrue(res.requiere_revision_humana)
            self.assertGreater(len(res.hallazgos), 0)

    def test_bloquea_imputaciones_penales_sin_sentencia(self) -> None:
        casos = [
            "Es culpable de corrupción.",
            "Un ladrón en el municipio.",
            "El funcionario corrupto.",
            "Es un delincuente.",
            "Se robó los fondos públicos.",
            "Malversó el dinero del agua.",
            "Tiene enriquecimiento ilícito comprobado.",
        ]
        for frase in casos:
            res = auditar_texto_editorial(frase)
            self.assertFalse(res.aprobado_borrador, f"Debió bloquear: {frase}")
            self.assertTrue(res.requiere_revision_humana)

    def test_permite_verbos_reales_senatoriales(self) -> None:
        frase = (
            "Inspeccionamos la obra paralizada, exigimos formalmente el informe "
            "y se registró el compromiso ante los vecinos."
        )
        res = auditar_texto_editorial(frase)
        self.assertTrue(res.aprobado_borrador)
        self.assertTrue(res.requiere_revision_humana)
        self.assertEqual(res.hallazgos, [])

    def test_regex_ticket_buzon(self) -> None:
        self.assertTrue(validar_ticket_buzon("TC-2026-001"))
        self.assertTrue(validar_ticket_buzon("TC-2026-1234"))
        self.assertFalse(validar_ticket_buzon("TC-2025-001"))
        self.assertFalse(validar_ticket_buzon("TC-2026-12"))
        self.assertFalse(validar_ticket_buzon("TC-2026-ABC"))
        self.assertFalse(validar_ticket_buzon("EXP-001"))
        self.assertFalse(validar_ticket_buzon(""))


class TestSchemasYPremiereBridge(unittest.TestCase):
    def _crear_sesion_ejemplo(self) -> AnalisisSesion:
        clip1 = ClipViral(
            id_clip="clip_01",
            inicio_seg=10.0,
            fin_seg=42.5,
            titulo_gancho="Inspeccionamos el avance real en Oxapampa",
            texto_tercio_superior="OBRA BAJO SEGUIMIENTO",
            transcripcion="Fiscalizamos los plazos de entrega del expediente.",
            rol_toma=RolToma.A_ROLL,
            serie_sugerida=SerieEditorial.OBRAS_SEGUIMIENTO,
            provincia_foco=ProvinciaPASC.OXAPAMPA,
            interlocutor="Senador",
            requiere_broll_apoyo=True,
            prompt_broll_en="Vertical documentary view of mountain road construction site in Peru",
            folio_o_fuente_mencionada="Oficio 014-2026",
            expediente_pasc="EXP-PASC-014",
            ticket_buzon="TC-2026-045",
        )
        clip2 = ClipViral(
            id_clip="clip_02",
            inicio_seg=60.0,
            fin_seg=85.0,
            titulo_gancho="Logramos esta obra para el pueblo",
            texto_tercio_superior="ALERTA DE TEXTO",
            transcripcion="Vecinos relatan espera de dos años.",
            rol_toma=RolToma.TESTIMONIO,
            serie_sugerida=SerieEditorial.LO_QUE_PASA,
            provincia_foco=ProvinciaPASC.DAC,
            interlocutor="Vecino",
            prompt_broll_en="Documentary wide shot of rural town square in Pasco, Peru",
            expediente_pasc="EXP-PASC-014",
            ticket_buzon="TC-2026-045",
        )
        return AnalisisSesion(
            archivo_fuente=r"D:\Works 2050\PO - Percy Osorio 2031\video campo.mp4",
            tipo_pieza=TipoPieza.SEMANA_REPRESENTACION,
            duracion_seg=120.0,
            ancho_px=3840,
            alto_px=2160,
            fps_fuente=29.97,
            provincia_contexto=ProvinciaPASC.OXAPAMPA,
            expediente_pasc="EXP-PASC-014",
            ticket_buzon="TC-2026-045",
            resumen_ejecutivo="Resumen de prueba para verificación.",
            clips=[clip1, clip2],
        )

    def test_validacion_pydantic_rechaza_ticket_o_rango_invalido(self) -> None:
        with self.assertRaises(ValidationError):
            ClipViral(
                id_clip="clip_bad",
                inicio_seg=5.0,
                fin_seg=15.0,
                titulo_gancho="Test",
                rol_toma=RolToma.A_ROLL,
                serie_sugerida=SerieEditorial.PERCY_EXPLICA,
                provincia_foco=ProvinciaPASC.PASCO,
                interlocutor="Senador",
                ticket_buzon="TC-2025-99",
            )
        with self.assertRaises(ValidationError):
            ClipViral(
                id_clip="clip_bad_time",
                inicio_seg=20.0,
                fin_seg=10.0,
                titulo_gancho="Test",
                rol_toma=RolToma.A_ROLL,
                serie_sugerida=SerieEditorial.PERCY_EXPLICA,
                provincia_foco=ProvinciaPASC.PASCO,
                interlocutor="Senador",
            )

    def test_esquema_google_genai_sin_exclusive_bounds(self) -> None:
        """Verifica que los modelos Pydantic sean 100% compatibles con types.Schema."""
        for modelo in (ClipViral, AnalisisSesion, _RespuestaGemini):
            json_schema = modelo.model_json_schema()
            prohibidas = _buscar_claves_prohibidas(
                json_schema, {"exclusiveMinimum", "exclusiveMaximum"}
            )
            self.assertEqual(
                prohibidas,
                [],
                f"{modelo.__name__} emite claves incompatibles con google-genai: {prohibidas}",
            )

            # Validar conversión directa por google-genai types.Schema y GenerateContentConfig
            cfg = types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=modelo,
                temperature=0.2,
            )
            self.assertIsNotNone(cfg.response_schema)

            # Si la versión de SDK expone Schema.from_json_schema o t_schema, validarlo
            if hasattr(types.Schema, "model_validate"):
                from google.genai import _transformers

                t_schema = _transformers.t_schema(None, modelo)
                self.assertIsInstance(t_schema, types.Schema)

    def test_guardrails_no_aborta_lote(self) -> None:
        sesion = aplicar_guardrails_sesion(self._crear_sesion_ejemplo())
        self.assertTrue(sesion.requiere_revision_humana)
        self.assertTrue(sesion.clips[0].aprobado_borrador)
        self.assertFalse(sesion.clips[1].aprobado_borrador)
        self.assertGreater(len(sesion.clips[1].hallazgos_guardrails), 0)
        self.assertGreater(len(sesion.hallazgos_globales), 0)

    def test_xml_premiere_estructura_bins_y_marcadores(self) -> None:
        sesion = aplicar_guardrails_sesion(self._crear_sesion_ejemplo())
        xml_str = construir_xml_premiere(sesion)
        root = ET.fromstring(xml_str)
        self.assertEqual(root.tag, "xmeml")
        self.assertEqual(root.attrib.get("version"), "4")

        # Verificar <sequence> directo bajo <xmeml> (sin <project> ni <bin>)
        self.assertIsNone(root.find("./project"))
        self.assertEqual(root.findall(".//bin"), [])
        self.assertEqual([child.tag for child in list(root)], ["sequence"])

        # Verificar que <file id="file-master"> se define completo SOLO una vez
        file_defs = [
            el for el in root.findall(".//file[@id='file-master']") if len(list(el)) > 0
        ]
        file_refs = [
            el for el in root.findall(".//file[@id='file-master']") if len(list(el)) == 0
        ]
        self.assertEqual(len(file_defs), 1)
        self.assertGreater(len(file_refs), 0)

        # Verificar pathurl con formato exacto de Premiere Pro 26.2.0 (D%3a/) y espacios codificados
        pathurl = file_defs[0].findtext("pathurl")
        self.assertIsNotNone(pathurl)
        assert pathurl is not None
        self.assertTrue(pathurl.startswith("file://localhost/D%3a/"))
        self.assertIn("%20", pathurl)
        self.assertNotIn("\\", pathurl)

        # Verificar <channelcount>2</channelcount> y samplerate 44100 en <file><media><audio>
        master_audio = file_defs[0].find("./media/audio")
        self.assertIsNotNone(master_audio)
        assert master_audio is not None
        self.assertEqual(master_audio.findtext("channelcount"), "2")
        self.assertEqual(master_audio.findtext("./samplecharacteristics/samplerate"), "44100")

        # Verificar secuencia vertical 9:16 (1080x1920) @ 30 fps y dimensiones reales en <file> máster
        seq = root.find(".//sequence[@id='seq-master-po']")
        self.assertIsNotNone(seq)
        assert seq is not None
        self.assertEqual(seq.attrib.get("explodedTracks"), "true")
        self.assertEqual(seq.attrib.get("MZ.Sequence.PreviewFrameSizeWidth"), "1080")
        self.assertEqual(seq.attrib.get("MZ.Sequence.PreviewFrameSizeHeight"), "1920")
        self.assertIsNotNone(seq.find("./uuid"))
        self.assertEqual(seq.findtext("./rate/timebase"), "30")
        self.assertEqual(seq.findtext("./rate/ntsc"), "FALSE")
        self.assertIsNotNone(seq.find("./timecode"))
        seq_vsc = seq.find("./media/video/format/samplecharacteristics")
        self.assertIsNotNone(seq_vsc)
        assert seq_vsc is not None
        self.assertEqual(seq_vsc.findtext("width"), "1080")
        self.assertEqual(seq_vsc.findtext("height"), "1920")
        self.assertEqual(seq_vsc.findtext("pixelaspectratio"), "square")
        self.assertEqual(seq_vsc.findtext("anamorphic"), "FALSE")
        self.assertEqual(seq_vsc.findtext("colordepth"), "24")
        self.assertEqual(seq_vsc.findtext("./codec/name"), "Apple ProRes 422")

        master_vsc = file_defs[0].find("./media/video/samplecharacteristics")
        self.assertIsNotNone(master_vsc)
        assert master_vsc is not None
        self.assertEqual(master_vsc.findtext("width"), "3840")
        self.assertEqual(master_vsc.findtext("height"), "2160")

        # Verificar audio explotado en 2 pistas Mono con <outputs> y <outputchannelindex>
        seq_audio = seq.find("./media/audio")
        self.assertIsNotNone(seq_audio)
        assert seq_audio is not None
        self.assertEqual(seq_audio.findtext("numOutputChannels"), "1")
        self.assertEqual(seq_audio.findtext("./format/samplecharacteristics/depth"), "16")
        self.assertEqual(seq_audio.findtext("./format/samplecharacteristics/samplerate"), "44100")
        output_groups = seq_audio.findall("./outputs/group")
        self.assertEqual(len(output_groups), 2)
        for ch_idx, grp in enumerate(output_groups, start=1):
            self.assertEqual(grp.findtext("index"), str(ch_idx))
            self.assertEqual(grp.findtext("numchannels"), "1")
            self.assertEqual(grp.findtext("downmix"), "0")
            self.assertEqual(grp.findtext("./channel/index"), str(ch_idx))
        a_tracks = seq_audio.findall("./track")
        self.assertEqual(len(a_tracks), 2)
        for ch_idx, trk in enumerate(a_tracks, start=1):
            self.assertEqual(trk.attrib.get("premiereTrackType"), "Mono")
            self.assertEqual(trk.findtext("enabled"), "TRUE")
            self.assertEqual(trk.findtext("locked"), "FALSE")
            self.assertEqual(trk.findtext("outputchannelindex"), str(ch_idx))

        v_track = seq.find("./media/video/track")
        self.assertIsNotNone(v_track)
        assert v_track is not None
        self.assertEqual(v_track.findtext("enabled"), "TRUE")
        self.assertEqual(v_track.findtext("locked"), "FALSE")

        v_clipitems = v_track.findall("./clipitem")
        self.assertEqual(len(v_clipitems), 2)
        for ci in v_clipitems:
            start_i = int(ci.findtext("start") or "-1")
            end_i = int(ci.findtext("end") or "-1")
            in_i = int(ci.findtext("in") or "-1")
            out_i = int(ci.findtext("out") or "-1")
            dur_i = int(ci.findtext("duration") or "-1")
            self.assertGreater(end_i, start_i)
            self.assertGreater(out_i, in_i)
            self.assertGreater(dur_i, 0)
            self.assertEqual(ci.findtext("masterclipid"), "masterclip-1")
            self.assertEqual(ci.findtext("alphatype"), "none")
            self.assertEqual(ci.findtext("pproTicksIn"), str(in_i * 8_467_200_000))
            self.assertEqual(ci.findtext("pproTicksOut"), str(out_i * 8_467_200_000))
            self.assertIsNotNone(ci.find("./logginginfo"))
            self.assertIsNotNone(ci.find("./colorinfo"))
            self.assertIsNotNone(ci.find("./labels"))
            links = ci.findall("./link")
            self.assertEqual(len(links), 3)
            for lk in links:
                self.assertIsNotNone(lk.findtext("linkclipref"))
                self.assertIn(lk.findtext("mediatype"), ("video", "audio"))
                self.assertIsNotNone(lk.findtext("trackindex"))
                self.assertIsNotNone(lk.findtext("clipindex"))

        for trk in a_tracks:
            a_clipitems = trk.findall("./clipitem")
            self.assertEqual(len(a_clipitems), 2)
            for aci in a_clipitems:
                self.assertEqual(aci.attrib.get("premiereChannelType"), "stereo")
                self.assertEqual(aci.findtext("masterclipid"), "masterclip-1")
                self.assertIsNotNone(aci.findtext("pproTicksIn"))
                self.assertIsNotNone(aci.findtext("pproTicksOut"))
                self.assertEqual(len(aci.findall("./link")), 3)

        # Verificar marcadores simplificados (<name>, <comment>, <in>, <out>, sin atributos)
        markers = seq.findall("./marker")
        self.assertEqual(len(markers), 2)
        for m in markers:
            self.assertEqual(m.attrib, {})
            self.assertEqual(
                [child.tag for child in list(m)],
                ["name", "comment", "in", "out"],
            )
        comment_0 = markers[0].findtext("comment") or ""
        for campo in (
            "titulo_gancho: Inspeccionamos el avance real en Oxapampa",
            "serie_sugerida: OBRAS_BAJO_SEGUIMIENTO",
            "provincia_foco: Oxapampa",
            "expediente_pasc: EXP-PASC-014",
            "prompt_broll_en: Vertical documentary view of mountain road construction site in Peru",
        ):
            self.assertIn(campo, comment_0)

    def test_xml_premiere_ntsc_false_para_30fps_y_escape_xml(self) -> None:
        sesion = self._crear_sesion_ejemplo()
        sesion.fps_fuente = 30.0
        sesion.clips[0].titulo_gancho = "Fiscalización & control <SE@CE>"
        xml_str = construir_xml_premiere(sesion)
        self.assertIn("&amp;", xml_str)
        self.assertIn("&lt;SE@CE&gt;", xml_str)
        root = ET.fromstring(xml_str)
        self.assertEqual(root.findtext(".//sequence/rate/timebase"), "30")
        self.assertEqual(root.findtext(".//sequence/rate/ntsc"), "FALSE")
        self.assertEqual(
            root.findtext(".//sequence/marker/name"),
            "Fiscalización & control <SE@CE>",
        )

    def test_xml_premiere_sanitiza_nombres_y_escapa_ampersand(self) -> None:
        sesion = self._crear_sesion_ejemplo()
        sesion.clips[0].id_clip = "clip:01/test*?"
        sesion.clips[0].titulo_gancho = "Agua & Saneamiento: Informe <2026>"
        xml_str = construir_xml_premiere(sesion)
        self.assertIn("Agua &amp; Saneamiento: Informe &lt;2026&gt;", xml_str)
        root = ET.fromstring(xml_str)
        nombre_clip = root.findtext(".//sequence/media/video/track/clipitem/name") or ""
        for prohibido in (":", "/", "\\", "*", "?", '"', "<", ">", "|"):
            self.assertNotIn(prohibido, nombre_clip)
        self.assertEqual(
            root.findtext(".//sequence/marker/name"),
            "Agua & Saneamiento: Informe <2026>",
        )

    def test_advertir_compatibilidad_premiere(self) -> None:
        aviso_mkv = advertir_compatibilidad_premiere(
            Path("entrevista.mkv"), {"codec_video": "vp9"}
        )
        self.assertIsNotNone(aviso_mkv)
        assert aviso_mkv is not None
        self.assertIn(".mkv", aviso_mkv)
        self.assertIn("vp9", aviso_mkv)

        aviso_ok = advertir_compatibilidad_premiere(
            Path("reunion.mp4"), {"codec_video": "h264"}
        )
        self.assertIsNone(aviso_ok)

    def test_exportar_artefactos_adobe(self) -> None:
        sesion = aplicar_guardrails_sesion(self._crear_sesion_ejemplo())
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "run_ejemplo"
            artefactos = exportar_artefactos_adobe(sesion, output_dir=out_dir)

            self.assertEqual(artefactos["secuencia_premiere_xml"].parent.name, "01_Premiere")
            self.assertEqual(artefactos["cortes_premiere"].parent.name, "01_Premiere")
            self.assertEqual(artefactos["analisis_sesion"].parent.name, "03_Metadata")
            self.assertEqual(artefactos["manifiesto_pasc"].parent.name, "03_Metadata")
            self.assertEqual(artefactos["estilo_subtitulos_po"].parent.name, "03_Metadata")
            self.assertEqual(artefactos["prompts_broll"].parent.name, "04_Broll")
            self.assertTrue(artefactos["analisis_sesion"].is_file())
            self.assertTrue(artefactos["manifiesto_pasc"].is_file())
            self.assertTrue(artefactos["secuencia_premiere_xml"].is_file())
            self.assertTrue(artefactos["cortes_premiere"].is_file())
            self.assertTrue(artefactos["estilo_subtitulos_po"].is_file())
            self.assertTrue(artefactos["prompts_broll"].is_file())
            self.assertTrue((out_dir / "02_SRT" / "clip_01.srt").is_file())
            self.assertTrue((out_dir / "02_SRT" / "clip_02.srt").is_file())
            self.assertFalse((out_dir / "05_Karaoke").exists())
            self.assertFalse((out_dir / "armar_reels_ae.jsx").exists())
            self.assertNotIn("armar_reels_ae", artefactos)

            xml_text = artefactos["secuencia_premiere_xml"].read_text(encoding="utf-8")
            self.assertIn("<xmeml", xml_text)
            self.assertIn("<sequence ", xml_text)
            self.assertNotIn("<project>", xml_text)

            edl_text = artefactos["cortes_premiere"].read_text(encoding="utf-8")
            self.assertIn("FCM: NON-DROP FRAME", edl_text)
            self.assertIn("AA/V  C", edl_text)
            self.assertIn("clip_01", edl_text)

            manifiesto = json.loads(
                artefactos["manifiesto_pasc"].read_text(encoding="utf-8")
            )
            self.assertTrue(manifiesto["requiere_revision_humana"])
            self.assertEqual(manifiesto["clips_con_alertas"], 1)
            self.assertEqual(manifiesto["flujo_edicion"], "Adobe Premiere Pro")
            self.assertIn("estilo_subtitulos_po", manifiesto)

    def test_segmentar_srt_dinamico_y_estilo_po(self) -> None:
        import re

        srt_largo = (
            "1\n"
            "00:00:00,000 --> 00:00:30,000\n"
            "Señora superintendenta, ¿por qué existen siete inspectores en teletrabajo? "
            "Nuestros trabajadores presentan denuncias constantes por vulneración de derechos "
            "laborales, y la fiscalización técnica debe realizarse en campo.\n"
        )
        resultado = segmentar_srt_dinamico(srt_largo, duracion_clip=30.0, max_palabras=5, max_chars=34)
        bloques = [b.strip() for b in resultado.strip().split("\n\n") if b.strip()]
        self.assertGreater(len(bloques), 5)

        ts_re = re.compile(
            r"^(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> (\d{2}):(\d{2}):(\d{2}),(\d{3})$"
        )
        prev_end = 0.0
        texto_reconstruido: list[str] = []
        for idx, bloque in enumerate(bloques, start=1):
            lineas = bloque.split("\n")
            self.assertEqual(lineas[0], str(idx))
            m = ts_re.match(lineas[1])
            self.assertIsNotNone(m, f"Timestamp inválido: {lineas[1]}")
            assert m is not None
            g = [int(v) for v in m.groups()]
            ini = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000.0
            fin = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000.0
            if idx == 1:
                self.assertAlmostEqual(ini, 0.0, places=3)
            self.assertGreaterEqual(ini, prev_end - 1e-3)
            self.assertGreater(fin, ini)
            prev_end = fin
            cue_txt = " ".join(lineas[2:])
            self.assertLessEqual(len(cue_txt.split(" ")), 5)
            texto_reconstruido.append(cue_txt)

        # Tiempo total conservado
        self.assertAlmostEqual(prev_end, 30.0, places=3)

        # Ortografía, tildes, comas y ¿? intactas
        unido = " ".join(texto_reconstruido)
        for token in ("Señora", "superintendenta,", "¿por", "qué", "teletrabajo?", "vulneración", "técnica", "campo."):
            self.assertIn(token, unido)

        # Validar estilo_subtitulos_po.json
        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "estilo_subtitulos_po.json"
            generar_estilo_subtitulos_po(destino)
            contenido = destino.read_text(encoding="utf-8")
            data = json.loads(contenido)
            self.assertEqual(data, construir_estilo_subtitulos_po())
            self.assertIn("Roboto Condensed", contenido)
            self.assertIn("Roboto", contenido)
            for hex_code in ("#F8F7F3", "#423626", "#D32213", "#1C2F24", "#1B7740"):
                self.assertIn(hex_code, contenido)

    def test_karaoke_hex_a_ass_y_escapado_rutas(self) -> None:
        # Conversión exacta HEX (#RRGGBB) -> ASS BGR (&HAABBGGRR&)
        self.assertEqual(hex_a_ass_bgr("#D32213"), "&H001322D3&")
        self.assertEqual(hex_a_ass_bgr("#F8F7F3"), "&H00F3F7F8&")
        self.assertEqual(hex_a_ass_bgr("#423626"), "&H00263642&")
        self.assertEqual(hex_a_ass_bgr("#1B7740"), "&H0040771B&")
        self.assertEqual(hex_a_ass_bgr("#1C2F24"), "&H00242F1C&")
        self.assertEqual(hex_a_ass_bgr("#423626", alpha="66"), "&H66263642&")

        # Alias oficiales de color activo
        self.assertEqual(resolver_color_activo("rojo"), COLORES_ACTIVOS["rojo"])
        self.assertEqual(resolver_color_activo("evidencia"), "#1B7740")
        self.assertEqual(resolver_color_activo("verde"), "#1C2F24")
        self.assertEqual(resolver_color_activo("#1b7740"), "#1B7740")
        with self.assertRaises(ValueError):
            resolver_color_activo("azul_invalido")

        # Escapado de rutas Windows con espacios y ':'
        ruta_win = r"D:\Works 2050\PO - Percy Osorio\output_viral\ass\clip_01.ass"
        escapada = escapar_ruta_ffmpeg_ass(ruta_win)
        self.assertTrue(escapada.startswith("'"))
        self.assertTrue(escapada.endswith("'"))
        self.assertNotIn("\\ ", escapada)
        self.assertIn(r"D\:/", escapada)
        self.assertIn("PO - Percy Osorio", escapada)

        # ASS generado con eventos palabra por palabra y colores oficiales
        ass_txt = construir_ass_karaoke(
            [(0.0, 2.0, "Exigimos informes técnicos")],
            color_activo="evidencia",
        )
        self.assertIn("PlayResX: 1080", ass_txt)
        self.assertIn("PlayResY: 1920", ass_txt)
        self.assertIn("Roboto Condensed", ass_txt)
        self.assertIn("&H00F3F7F8&", ass_txt)
        self.assertIn("&H0040771B&", ass_txt)
        self.assertIn("&H00263642&", ass_txt)
        dialogues = [ln for ln in ass_txt.splitlines() if ln.startswith("Dialogue:")]
        self.assertEqual(len(dialogues), 3)

    def test_crear_carpeta_salida_sanitiza_y_versiona(self) -> None:
        from datetime import date

        self.assertEqual(
            sanitizar_slug_ruta("Reunión Técnico: Oxapampa (2026)!"),
            "Reunion_Tecnico_Oxapampa_2026",
        )
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "output_viral"
            fecha = date(2026, 12, 31)
            r1 = crear_carpeta_salida(
                output_base=base,
                video_path=r"D:\Videos\Sesión Oxapampa #1.mp4",
                expediente="PASC-2026-001",
                fecha=fecha,
            )
            self.assertEqual(r1.parent.name, "2026-12")
            self.assertEqual(r1.name, "2026-12-31_Sesion_Oxapampa_1_PASC-2026-001")
            self.assertTrue(r1.is_dir())

            # Colisión sin overwrite -> _v2 y luego _v3
            r2 = crear_carpeta_salida(
                output_base=base,
                video_path=r"D:\Videos\Sesión Oxapampa #1.mp4",
                expediente="PASC-2026-001",
                fecha=fecha,
            )
            self.assertEqual(r2.name, "2026-12-31_Sesion_Oxapampa_1_PASC-2026-001_v2")
            r3 = crear_carpeta_salida(
                output_base=base,
                video_path=r"D:\Videos\Sesión Oxapampa #1.mp4",
                expediente="PASC-2026-001",
                fecha=fecha,
            )
            self.assertEqual(r3.name, "2026-12-31_Sesion_Oxapampa_1_PASC-2026-001_v3")

            # Con overwrite=True reutiliza la carpeta base
            r_ow = crear_carpeta_salida(
                output_base=base,
                video_path=r"D:\Videos\Sesión Oxapampa #1.mp4",
                expediente="PASC-2026-001",
                fecha=fecha,
                overwrite=True,
            )
            self.assertEqual(r_ow, r1)

    def test_exportar_xml_premiere_directo(self) -> None:
        sesion = aplicar_guardrails_sesion(self._crear_sesion_ejemplo())
        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "custom_premiere.xml"
            ruta = exportar_xml_premiere(sesion, destino)
            self.assertEqual(ruta, destino)
            self.assertTrue(ruta.is_file())
            root = ET.fromstring(ruta.read_text(encoding="utf-8"))
            self.assertEqual(root.tag, "xmeml")


class TestEnterpriseV2(unittest.TestCase):
    def test_anclas_inei_pasco_2025(self) -> None:
        from senado_viral.analyzer import cargar_anclas_inei, obtener_bloque_inei_provincia

        data = cargar_anclas_inei()
        self.assertEqual(data["comision_referencia"], "Comisión de Gestión del Estado y Contraloría")
        self.assertEqual(data["provincias"]["Pasco"]["poblacion_hab"], 115583)
        self.assertEqual(data["provincias"]["Pasco"]["agua_24h_chuquimarca_pct"], 1.1)
        self.assertEqual(data["provincias"]["Pasco"]["cortes_diarios_chuquimarca_pct"], 98.9)
        self.assertEqual(data["provincias"]["Oxapampa"]["poblacion_hab"], 103964)
        self.assertEqual(data["provincias"]["Oxapampa"]["porcentaje_suelo_regional_pct"], 71.0)
        self.assertEqual(data["provincias"]["Oxapampa"]["sin_alcantarillado_pct"], 64.4)
        self.assertEqual(data["provincias"]["Oxapampa"]["densidad_hab_km2"], 5.9)
        self.assertEqual(data["provincias"]["Daniel Alcides Carrión"]["poblacion_hab"], 43807)
        self.assertEqual(data["provincias"]["Daniel Alcides Carrión"]["idh"], 0.468)
        self.assertEqual(data["provincias"]["Daniel Alcides Carrión"]["ingreso_per_capita_soles"], 432)
        self.assertEqual(data["provincias"]["Daniel Alcides Carrión"]["sin_internet_pct"], 98.6)

        bloque = obtener_bloque_inei_provincia(ProvinciaPASC.OXAPAMPA)
        self.assertEqual(bloque["provincia"], "Oxapampa")
        self.assertIn("resumen_prompt", bloque["datos"])

    def test_guardrails_v2_ley_29733_crisis_y_trazabilidad(self) -> None:
        from senado_viral.guardrails import (
            PLANTILLA_CRISIS_OFICIAL,
            auditar_texto_editorial,
            sanitizar_trazabilidad,
        )

        # Ley N° 29733 (datos ficticios)
        res_pii = auditar_texto_editorial(
            "Mi DNI es 12345678, llámame al +51 987654321 o escribe a vecino@example.com."
        )
        self.assertTrue(res_pii.requiere_anonimizacion_premiere)
        self.assertFalse(res_pii.aprobado_borrador)
        self.assertEqual(res_pii.severidad_maxima, "ALTA")
        self.assertTrue(
            any(a.regla == "LEY_29733_DATOS_PERSONALES" for a in res_pii.alertas_guardrails)
        )

        # Protocolo de crisis / seguridad
        res_crisis = auditar_texto_editorial(
            "Ante amenazas en la zona se suspende la audiencia por razones de seguridad; es un escándalo."
        )
        self.assertTrue(res_crisis.es_contexto_crisis)
        self.assertEqual(res_crisis.plantilla_crisis_sugerida, PLANTILLA_CRISIS_OFICIAL)
        self.assertTrue(
            any(a.regla == "PROTOCOLO_CRISIS_SEGURIDAD" for a in res_crisis.alertas_guardrails)
        )

        # Verbos reales con acto oficial adjunto -> sin alerta de VERBOS_REALES
        res_acto = auditar_texto_editorial(
            "Logramos registrar la observación en el acta.",
            tiene_acto_oficial_adjunto=True,
        )
        self.assertFalse(
            any(a.regla == "VERBOS_REALES" for a in res_acto.alertas_guardrails)
        )

        # Trazabilidad determinista
        self.assertEqual(sanitizar_trazabilidad("PASC-2026-009", "TC-2026-007"), ("PASC-2026-009", "TC-2026-007"))
        self.assertEqual(sanitizar_trazabilidad("", "INVENTADO-123"), ("", ""))

    def test_vad_silencedetect_y_snap_bordes(self) -> None:
        from senado_viral.vad_transcribe import (
            ajustar_bordes_a_silencio,
            exportar_speech_segments,
            parsear_silencedetect_stderr,
        )

        stderr = (
            "[silencedetect @ 00] silence_start: 0.0\n"
            "[silencedetect @ 00] silence_end: 1.2 | silence_duration: 1.2\n"
            "[silencedetect @ 00] silence_start: 5.8\n"
            "[silencedetect @ 00] silence_end: 7.0 | silence_duration: 1.2\n"
            "[silencedetect @ 00] silence_start: 11.5\n"
            "[silencedetect @ 00] silence_end: 12.0 | silence_duration: 0.5\n"
        )
        segs = parsear_silencedetect_stderr(stderr, duracion_total_seg=12.0)
        self.assertEqual(len(segs), 2)
        self.assertAlmostEqual(segs[0]["inicio_seg"], 1.2, places=2)
        self.assertAlmostEqual(segs[0]["fin_seg"], 5.8, places=2)
        self.assertAlmostEqual(segs[1]["inicio_seg"], 7.0, places=2)
        self.assertAlmostEqual(segs[1]["fin_seg"], 11.5, places=2)

        # Snap de bordes dentro de tolerancia de 0.6s
        ini, fin = ajustar_bordes_a_silencio(1.5, 5.4, segs, tolerancia_seg=0.6)
        self.assertAlmostEqual(ini, 1.2, places=2)
        self.assertAlmostEqual(fin, 5.8, places=2)

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "03_Metadata" / "speech_segments.json"
            exportar_speech_segments(segs, dest, archivo_fuente="test.mp4")
            self.assertTrue(dest.is_file())
            payload = json.loads(dest.read_text(encoding="utf-8"))
            self.assertEqual(payload["total_segmentos"], 2)

    def test_manifiesto_v2_arco_narrativo_y_logging_stdlib(self) -> None:
        from senado_viral.analyzer import ArcoNarrativoPO
        from senado_viral.logging_setup import cerrar_logging, configurar_logging

        arco = ArcoNarrativoPO(
            gancho_documento="Oficio N° 014-2026 y cifra INEI 2025",
            problema_ciudadano="98.9% enfrenta cortes diarios de agua en Chuquimarca",
            responsable_legal="GORE Pasco / EPS",
            accion_senador="Exigimos formalmente el informe técnico",
            compromiso_seguimiento="Revisión en tablero mensual de respuestas",
        )
        clip = ClipViral(
            id_clip="clip_01",
            inicio_seg=0.0,
            fin_seg=15.0,
            titulo_gancho="Inspeccionamos agua en Chuquimarca",
            rol_toma=RolToma.A_ROLL_SENADOR,
            serie_sugerida=SerieEditorial.OBRAS_BAJO_SEGUIMIENTO,
            provincia_foco=ProvinciaPASC.PASCO,
            interlocutor="Senador",
            arco_narrativo=arco,
            expediente_pasc="PASC-2026-001",
        )
        sesion = AnalisisSesion(
            archivo_fuente=r"D:\Videos\pasco.mp4",
            tipo_pieza=TipoPieza.SEMANA_REPRESENTACION,
            duracion_seg=60.0,
            provincia_contexto=ProvinciaPASC.PASCO,
            expediente_pasc="PASC-2026-001",
            clips=[clip],
        )
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = crear_carpeta_salida(Path(tmp) / "out", "pasco.mp4", expediente="PASC-2026-001")
            for sub in ("01_Premiere", "02_SRT", "03_Metadata", "04_Broll"):
                self.assertTrue((run_dir / sub).is_dir())
            self.assertFalse((run_dir / "05_Karaoke").exists())

            logger, log_path = configurar_logging(run_dir=run_dir, video_stem="pasco")
            logger.info("Prueba de logging stdlib")
            cerrar_logging()
            self.assertIsNotNone(log_path)
            assert log_path is not None
            self.assertTrue(log_path.is_file())
            self.assertIn("Prueba de logging stdlib", log_path.read_text(encoding="utf-8"))

            artefactos = exportar_artefactos_adobe(sesion, output_dir=run_dir)
            manifiesto = json.loads(artefactos["manifiesto_pasc"].read_text(encoding="utf-8"))
            self.assertEqual(manifiesto["schema_version"], "2.0")
            self.assertEqual(manifiesto["estado_revision"], "BORRADOR_PENDIENTE_LEGAL")
            self.assertTrue(manifiesto["requiere_revision_humana"])
            self.assertIn("datos_inei_anclados", manifiesto)
            self.assertIn("ley_29733_flags", manifiesto)
            self.assertIn("portal_web_destino", manifiesto)
            self.assertEqual(manifiesto["portal_web_destino"]["dominio"], "percyosorio.pe")
            self.assertEqual(len(manifiesto["carruseles_obras_bajo_seguimiento"]), 1)
            self.assertEqual(
                manifiesto["clips"][0]["arco_narrativo"]["responsable_legal"],
                "GORE Pasco / EPS",
            )

    def test_modo_campo_y_watcher_estabilidad(self) -> None:
        from senado_viral.campo import procesar_carpeta_campo
        from senado_viral.watcher import archivo_esta_estable_y_desbloqueado, mover_a_processed

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            campo_dir = base / "campo_oxapampa"
            campo_dir.mkdir()
            (campo_dir / "01_oficio_seace.mp4").write_bytes(b"video_doc")
            (campo_dir / "02_testimonio_vecino.mp4").write_bytes(b"video_vec")
            (campo_dir / "03_entrevista_alcalde.mp4").write_bytes(b"video_alc")
            (campo_dir / "04_broll_obra.mp4").write_bytes(b"video_broll")
            (campo_dir / "05_senador_cierre.mp4").write_bytes(b"video_aroll")

            run_dir = crear_carpeta_salida(base / "out", campo_dir, expediente="PASC-CAMPO-1")
            artefactos = procesar_carpeta_campo(
                carpeta_campo=campo_dir,
                run_dir=run_dir,
                provincia=ProvinciaPASC.OXAPAMPA,
                expediente_pasc="PASC-CAMPO-1",
                usar_ffprobe=False,
                usar_vad=False,
            )
            self.assertTrue(artefactos["secuencia_premiere_xml"].is_file())
            self.assertTrue(artefactos["guia_montaje_campo"].is_file())
            guia = json.loads(artefactos["guia_montaje_campo"].read_text(encoding="utf-8"))
            self.assertEqual(guia["total_tomas"], 5)
            self.assertIn("1_gancho_documento", guia["arco_narrativo_5_pasos"])

            xml_root = ET.fromstring(artefactos["secuencia_premiere_xml"].read_text(encoding="utf-8"))
            seq_vsc = xml_root.find(".//sequence/media/video/format/samplecharacteristics")
            self.assertIsNotNone(seq_vsc)
            assert seq_vsc is not None
            self.assertEqual(seq_vsc.findtext("width"), "1080")
            self.assertEqual(seq_vsc.findtext("height"), "1920")

            # Helper de estabilidad y movimiento en watcher.py
            sample = base / "incoming.mp4"
            sample.write_bytes(b"0123456789")
            self.assertTrue(archivo_esta_estable_y_desbloqueado(sample, intervalo_seg=0.05, reintentos=2))
            moved = mover_a_processed(sample, processed_dir=base / "processed")
            self.assertTrue(moved.is_file())
            self.assertFalse(sample.exists())


if __name__ == "__main__":
    unittest.main()
