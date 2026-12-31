from __future__ import annotations

import json
import re
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from senado_viral.analyzer import AnalisisSesion, ClipViral
from senado_viral.config import (
    BINS_PREMIERE,
    FPS,
    FUENTE_CUERPO,
    FUENTE_CUERPO_POSTSCRIPT,
    FUENTE_TITULOS,
    FUENTE_TITULOS_POSTSCRIPT,
    OUTPUT_DIR,
    PALETA_HEX,
    REFERENCIA_PREMIERE_XML,
    TARGET_HEIGHT,
    TARGET_WIDTH,
)
from senado_viral.taxonomy import RolToma


def _segundos_a_timecode(segundos: float, fps: int = FPS) -> str:
    """Convierte segundos a timecode SMPTE HH:MM:SS:FF (non-drop)."""
    total_frames = max(0, int(round(segundos * fps)))
    ff = total_frames % fps
    total_seg = total_frames // fps
    ss = total_seg % 60
    total_min = total_seg // 60
    mm = total_min % 60
    hh = total_min // 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def _segundos_a_srt(segundos: float) -> str:
    """Convierte segundos a formato SRT HH:MM:SS,mmm."""
    total_ms = max(0, int(round(segundos * 1000.0)))
    ms = total_ms % 1000
    total_seg = total_ms // 1000
    ss = total_seg % 60
    total_min = total_seg // 60
    mm = total_min % 60
    hh = total_min // 60
    return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"


def _segundos_a_frames(segundos: float, fps: int = FPS) -> int:
    """Convierte segundos a número entero de fotogramas."""
    return max(0, int(round(segundos * fps)))


PPRO_TICKS_PER_SECOND: int = 254_016_000_000
AUDIO_SAMPLE_RATE: int = 44100


def _frames_a_ppro_ticks(frames: int, timebase: int = FPS, ntsc: bool = False) -> int:
    """Convierte fotogramas a ticks internos de Adobe Premiere Pro."""
    if ntsc:
        return int(round(frames * PPRO_TICKS_PER_SECOND * 1001 / (max(1, timebase) * 1000)))
    return int(round(frames * PPRO_TICKS_PER_SECOND / max(1, timebase)))


def _ruta_a_pathurl(ruta_archivo: str) -> str:
    """Convierte una ruta Windows/POSIX a pathurl exacto de Adobe Premiere Pro 26.2.0 (ej. D%3a)."""
    posix = ruta_archivo.replace("\\", "/")
    if len(posix) >= 2 and posix[1] == ":":
        drive = posix[0].upper()
        rest = posix[2:]
        encoded_rest = quote(rest, safe="/")
        return f"file://localhost/{drive}%3a{encoded_rest}"
    encoded = quote(posix, safe="/")
    if not encoded.startswith("/"):
        encoded = "/" + encoded
    return f"file://localhost{encoded}"


def _reel_name_edl(clip: ClipViral, idx: int) -> str:
    base = clip.id_clip.upper().replace("_", "")
    if not base:
        base = f"CLIP{idx:02d}"
    return base[:8].ljust(8)


def _bin_key_por_rol(rol: RolToma) -> str:
    if rol == RolToma.A_ROLL:
        return "a_roll"
    if rol in (RolToma.ENTREVISTA, RolToma.TESTIMONIO):
        return "entrevistas"
    return "b_roll"


def _add_rate(parent: ET.Element, timebase: int = FPS, ntsc: bool = False) -> ET.Element:
    rate = ET.SubElement(parent, "rate")
    ET.SubElement(rate, "timebase").text = str(timebase)
    ET.SubElement(rate, "ntsc").text = "TRUE" if ntsc else "FALSE"
    return rate


def _comentario_marcador(clip: ClipViral, analisis: AnalisisSesion) -> str:
    expediente = clip.expediente_pasc or analisis.expediente_pasc or "SIN_EXP"
    prompt_broll = clip.prompt_broll_en.strip() or (
        "Documentary vertical 9:16 b-roll of public infrastructure inspection "
        f"in {clip.provincia_foco.value}, Peru, natural daylight, neutral tone"
    )
    lineas = [
        f"titulo_gancho: {clip.titulo_gancho}",
        f"serie_sugerida: {clip.serie_sugerida.value}",
        f"provincia_foco: {clip.provincia_foco.value}",
        f"expediente_pasc: {expediente}",
        f"prompt_broll_en: {prompt_broll}",
    ]
    ticket = clip.ticket_buzon or analisis.ticket_buzon
    if ticket:
        lineas.append(f"ticket_buzon: {ticket}")
    lineas.append("revision_humana: OBLIGATORIA")
    return "\n".join(lineas)


_XML_INVALID_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_NOMBRE_INVALID_CHARS_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def _sanitizar_texto_xml(texto: str) -> str:
    """Elimina caracteres de control inválidos en XML 1.0 (ElementTree escapa &, <, >)."""
    return _XML_INVALID_CHARS_RE.sub("", texto or "")


def _sanitizar_nombre_premiere(texto: str, fallback: str = "ITEM_PO") -> str:
    """Sanitiza nombres de secuencia/clip para Premiere Pro."""
    limpio = _sanitizar_texto_xml(texto)
    limpio = _NOMBRE_INVALID_CHARS_RE.sub("_", limpio)
    limpio = re.sub(r"\s+", " ", limpio).strip(" ._")
    return limpio or fallback


def _add_marker(
    parent: ET.Element,
    name: str,
    comment: str,
    frame_in: int,
    frame_out: int,
) -> ET.Element:
    marker = ET.SubElement(parent, "marker")
    ET.SubElement(marker, "name").text = _sanitizar_texto_xml(name)
    ET.SubElement(marker, "comment").text = _sanitizar_texto_xml(comment)
    ET.SubElement(marker, "in").text = str(int(frame_in))
    ET.SubElement(marker, "out").text = str(int(frame_out))
    return marker


def _add_link(
    parent: ET.Element,
    linkclipref: str,
    mediatype: str,
    trackindex: int,
    clipindex: int,
) -> ET.Element:
    link = ET.SubElement(parent, "link")
    ET.SubElement(link, "linkclipref").text = linkclipref
    ET.SubElement(link, "mediatype").text = mediatype
    ET.SubElement(link, "trackindex").text = str(trackindex)
    ET.SubElement(link, "clipindex").text = str(clipindex)
    return link


def _add_logginginfo(parent: ET.Element) -> ET.Element:
    info = ET.SubElement(parent, "logginginfo")
    for tag in (
        "description",
        "scene",
        "shottake",
        "lognote",
        "good",
        "originalvideofilename",
        "originalaudiofilename",
    ):
        ET.SubElement(info, tag).text = ""
    return info


def _add_colorinfo(parent: ET.Element) -> ET.Element:
    info = ET.SubElement(parent, "colorinfo")
    for tag in ("lut", "lut1", "asc_sop", "asc_sat", "lut2"):
        ET.SubElement(info, tag).text = ""
    return info


def _add_labels(parent: ET.Element, label2: str) -> ET.Element:
    labels = ET.SubElement(parent, "labels")
    ET.SubElement(labels, "label2").text = label2
    return labels


def _add_video_codec(samplecharacteristics: ET.Element) -> ET.Element:
    codec = ET.SubElement(samplecharacteristics, "codec")
    ET.SubElement(codec, "name").text = "Apple ProRes 422"
    app = ET.SubElement(codec, "appspecificdata")
    ET.SubElement(app, "appname").text = "Final Cut Pro"
    ET.SubElement(app, "appmanufacturer").text = "Apple Inc."
    ET.SubElement(app, "appversion").text = "7.0"
    data = ET.SubElement(app, "data")
    qt = ET.SubElement(data, "qtcodec")
    ET.SubElement(qt, "codecname").text = "Apple ProRes 422"
    ET.SubElement(qt, "codectypename").text = "Apple ProRes 422"
    ET.SubElement(qt, "codectypecode").text = "apcn"
    ET.SubElement(qt, "codecvendorcode").text = "appl"
    ET.SubElement(qt, "spatialquality").text = "1024"
    ET.SubElement(qt, "temporalquality").text = "0"
    ET.SubElement(qt, "keyframerate").text = "0"
    ET.SubElement(qt, "datarate").text = "0"
    return codec


def _define_master_file(
    parent: ET.Element,
    file_id: str,
    fuente_nombre: str,
    pathurl: str,
    timebase: int,
    ntsc: bool,
    master_duration_frames: int,
    src_w: int,
    src_h: int,
    samplerate: int = AUDIO_SAMPLE_RATE,
    channelcount: int = 2,
) -> ET.Element:
    file_el = ET.SubElement(parent, "file", {"id": file_id})
    ET.SubElement(file_el, "name").text = fuente_nombre
    ET.SubElement(file_el, "pathurl").text = pathurl
    _add_rate(file_el, timebase, ntsc)
    ET.SubElement(file_el, "duration").text = str(master_duration_frames)
    tc = ET.SubElement(file_el, "timecode")
    _add_rate(tc, timebase, ntsc)
    ET.SubElement(tc, "string").text = "00:00:00:00"
    ET.SubElement(tc, "frame").text = "0"
    ET.SubElement(tc, "displayformat").text = "NDF"

    media = ET.SubElement(file_el, "media")
    video = ET.SubElement(media, "video")
    vsc = ET.SubElement(video, "samplecharacteristics")
    _add_rate(vsc, timebase, ntsc)
    ET.SubElement(vsc, "width").text = str(src_w)
    ET.SubElement(vsc, "height").text = str(src_h)
    ET.SubElement(vsc, "anamorphic").text = "FALSE"
    ET.SubElement(vsc, "pixelaspectratio").text = "square"
    ET.SubElement(vsc, "fielddominance").text = "none"

    audio = ET.SubElement(media, "audio")
    asc = ET.SubElement(audio, "samplecharacteristics")
    ET.SubElement(asc, "depth").text = "16"
    ET.SubElement(asc, "samplerate").text = str(samplerate)
    ET.SubElement(audio, "channelcount").text = str(channelcount)
    return file_el


def construir_xml_premiere(analisis: AnalisisSesion) -> str:
    """Construye FCP7 XML (xmeml v4) con <sequence> directo bajo <xmeml>, replicando
    exactamente la estructura exportada por Adobe Premiere Pro 26.2.0.

    - Cabecera <?xml version="1.0" encoding="UTF-8"?> y <!DOCTYPE xmeml>, <xmeml version="4">.
    - Sin <project> ni <bin>: <sequence> es hijo directo de <xmeml>.
    - Primera aparición de <file id="file-master"> completa dentro del primer <clipitem> de
      video; referencias posteriores vacías (<file id="file-master" />).
    - pathurl exacto (file://localhost/D%3a/...).
    - Secuencia estrictamente vertical 1080x1920 a 30 fps (ntsc=FALSE) con <codec> Apple ProRes 422,
      <colordepth>24</colordepth>, <audio><outputs> estéreo explotado en 2 pistas Mono con
      <outputchannelindex>, <pproTicksIn>/<pproTicksOut>, <link>, <logginginfo>, <colorinfo>,
      <labels> y marcadores simples.
    """
    seq_timebase = FPS
    seq_ntsc = False
    src_timebase = int(round(analisis.fps_fuente)) if analisis.fps_fuente > 0 else FPS
    src_ntsc = any(abs(analisis.fps_fuente - val) < 0.01 for val in (23.976, 29.97, 59.94))
    fuente_nombre = Path(analisis.archivo_fuente.replace("\\", "/")).name
    pathurl = _ruta_a_pathurl(analisis.archivo_fuente)
    src_w = int(analisis.ancho_px) if analisis.ancho_px > 0 else 1920
    src_h = int(analisis.alto_px) if analisis.alto_px > 0 else 1080

    max_clip_fin = max((c.fin_seg for c in analisis.clips), default=0.0)
    master_dur_seg = max(analisis.duracion_seg, max_clip_fin, 1.0)
    master_dur_frames = max(1, _segundos_a_frames(master_dur_seg, seq_timebase))
    src_dur_frames = max(1, _segundos_a_frames(master_dur_seg, src_timebase))
    file_id = "file-master"
    master_clip_id = "masterclip-1"

    xmeml = ET.Element("xmeml", {"version": "4"})

    # Secuencia directa bajo <xmeml> (estrictamente 1080x1920 @ 30 fps)
    total_seq_frames = max(
        1,
        sum(
            max(
                1,
                _segundos_a_frames(clip.fin_seg, seq_timebase)
                - _segundos_a_frames(clip.inicio_seg, seq_timebase),
            )
            for clip in analisis.clips
        ),
    )
    total_seq_ticks = _frames_a_ppro_ticks(total_seq_frames, seq_timebase, seq_ntsc)
    seq_name = _sanitizar_nombre_premiere(
        f"PO_REELS_{analisis.tipo_pieza.value.upper()}_{analisis.provincia_contexto.value}",
        fallback="PO_REELS_SECUENCIA",
    )
    seq_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"osorio-pasc:{seq_name}:{pathurl}"))
    seq_attrs = {
        "id": "seq-master-po",
        "TL.SQAudioVisibleBase": "0",
        "TL.SQVideoVisibleBase": "0",
        "TL.SQVisibleBaseTime": "0",
        "TL.SQAVDividerPosition": "0.5",
        "TL.SQHideShyTracks": "0",
        "TL.SQHeaderWidth": "204",
        "Monitor.ProgramZoomOut": str(total_seq_ticks),
        "Monitor.ProgramZoomIn": "0",
        "TL.SQTimePerPixel": "0.83787167449139288",
        "MZ.EditLine": "0",
        "MZ.Sequence.PreviewFrameSizeHeight": str(TARGET_HEIGHT),
        "MZ.Sequence.PreviewFrameSizeWidth": str(TARGET_WIDTH),
        "MZ.Sequence.AudioTimeDisplayFormat": "200",
        "MZ.Sequence.PreviewRenderingClassID": "1061109567",
        "MZ.Sequence.PreviewRenderingPresetCodec": "1634755443",
        "MZ.Sequence.PreviewRenderingPresetPath": (
            r"EncoderPresets\SequencePreview\9678af98-a7b7-4bdb-b477-7ac9c8df4a4e\QuickTime.epr"
        ),
        "MZ.Sequence.PreviewUseMaxRenderQuality": "false",
        "MZ.Sequence.PreviewUseMaxBitDepth": "false",
        "MZ.Sequence.EditingModeGUID": "9678af98-a7b7-4bdb-b477-7ac9c8df4a4e",
        "MZ.Sequence.VideoTimeDisplayFormat": "104",
        "MZ.WorkOutPoint": str(total_seq_ticks),
        "MZ.WorkInPoint": "0",
        "explodedTracks": "true",
    }
    sequence = ET.SubElement(xmeml, "sequence", seq_attrs)
    ET.SubElement(sequence, "uuid").text = seq_uuid
    ET.SubElement(sequence, "duration").text = str(total_seq_frames)
    _add_rate(sequence, seq_timebase, seq_ntsc)
    ET.SubElement(sequence, "name").text = seq_name

    media = ET.SubElement(sequence, "media")
    video = ET.SubElement(media, "video")
    v_format = ET.SubElement(video, "format")
    v_sc = ET.SubElement(v_format, "samplecharacteristics")
    _add_rate(v_sc, seq_timebase, seq_ntsc)
    _add_video_codec(v_sc)
    ET.SubElement(v_sc, "width").text = str(TARGET_WIDTH)
    ET.SubElement(v_sc, "height").text = str(TARGET_HEIGHT)
    ET.SubElement(v_sc, "anamorphic").text = "FALSE"
    ET.SubElement(v_sc, "pixelaspectratio").text = "square"
    ET.SubElement(v_sc, "fielddominance").text = "none"
    ET.SubElement(v_sc, "colordepth").text = "24"

    v_track = ET.SubElement(
        video,
        "track",
        {
            "TL.SQTrackShy": "0",
            "TL.SQTrackExpandedHeight": "41",
            "TL.SQTrackExpanded": "0",
            "MZ.TrackTargeted": "1",
        },
    )

    audio = ET.SubElement(media, "audio")
    ET.SubElement(audio, "numOutputChannels").text = "1"
    a_format = ET.SubElement(audio, "format")
    a_sc = ET.SubElement(a_format, "samplecharacteristics")
    ET.SubElement(a_sc, "depth").text = "16"
    ET.SubElement(a_sc, "samplerate").text = str(AUDIO_SAMPLE_RATE)

    outputs = ET.SubElement(audio, "outputs")
    for ch_idx in (1, 2):
        group = ET.SubElement(outputs, "group")
        ET.SubElement(group, "index").text = str(ch_idx)
        ET.SubElement(group, "numchannels").text = "1"
        ET.SubElement(group, "downmix").text = "0"
        channel = ET.SubElement(group, "channel")
        ET.SubElement(channel, "index").text = str(ch_idx)

    panner_attrs = {
        "TL.SQTrackAudioKeyframeStyle": "0",
        "TL.SQTrackShy": "0",
        "TL.SQTrackExpandedHeight": "41",
        "TL.SQTrackExpanded": "0",
        "MZ.TrackTargeted": "1",
        "PannerCurrentValue": "0.5",
        "PannerIsInverted": "true",
        "PannerStartKeyframe": "-91445760000000000,0.5,0,0,0,0,0,0",
        "PannerName": "Equilibrio",
        "totalExplodedTrackCount": "2",
        "premiereTrackType": "Mono",
    }
    a_track_1 = ET.SubElement(
        audio, "track", {**panner_attrs, "currentExplodedTrackIndex": "0"}
    )
    a_track_2 = ET.SubElement(
        audio, "track", {**panner_attrs, "currentExplodedTrackIndex": "1"}
    )

    marcadores_secuencia: list[tuple[str, str, int]] = []
    rec_cursor = 0
    for idx, clip in enumerate(analisis.clips, start=1):
        in_f = _segundos_a_frames(clip.inicio_seg, seq_timebase)
        out_f = max(in_f + 1, _segundos_a_frames(clip.fin_seg, seq_timebase))
        dur_f = out_f - in_f
        start_f = rec_cursor
        end_f = rec_cursor + dur_f
        rec_cursor = end_f

        ticks_in = _frames_a_ppro_ticks(in_f, seq_timebase, seq_ntsc)
        ticks_out = _frames_a_ppro_ticks(out_f, seq_timebase, seq_ntsc)

        nombre_clip = _sanitizar_nombre_premiere(
            f"{clip.id_clip}_{clip.provincia_foco.value}", fallback=f"clip_{idx:02d}"
        )
        comentario = _comentario_marcador(clip, analisis)
        v_id = f"vclipitem-{idx}"
        a1_id = f"aclipitem-1-{idx}"
        a2_id = f"aclipitem-2-{idx}"

        # Clipitem de video
        v_item = ET.SubElement(v_track, "clipitem", {"id": v_id})
        ET.SubElement(v_item, "masterclipid").text = master_clip_id
        ET.SubElement(v_item, "name").text = nombre_clip
        ET.SubElement(v_item, "enabled").text = "TRUE"
        ET.SubElement(v_item, "duration").text = str(master_dur_frames)
        _add_rate(v_item, seq_timebase, seq_ntsc)
        ET.SubElement(v_item, "start").text = str(start_f)
        ET.SubElement(v_item, "end").text = str(end_f)
        ET.SubElement(v_item, "in").text = str(in_f)
        ET.SubElement(v_item, "out").text = str(out_f)
        ET.SubElement(v_item, "pproTicksIn").text = str(ticks_in)
        ET.SubElement(v_item, "pproTicksOut").text = str(ticks_out)
        ET.SubElement(v_item, "alphatype").text = "none"
        if idx == 1:
            ET.SubElement(v_item, "pixelaspectratio").text = "square"
            ET.SubElement(v_item, "anamorphic").text = "FALSE"
            _define_master_file(
                v_item,
                file_id=file_id,
                fuente_nombre=fuente_nombre,
                pathurl=pathurl,
                timebase=src_timebase,
                ntsc=src_ntsc,
                master_duration_frames=src_dur_frames,
                src_w=src_w,
                src_h=src_h,
                samplerate=AUDIO_SAMPLE_RATE,
                channelcount=2,
            )
        else:
            ET.SubElement(v_item, "file", {"id": file_id})
        _add_link(v_item, v_id, "video", 1, idx)
        _add_link(v_item, a1_id, "audio", 1, idx)
        _add_link(v_item, a2_id, "audio", 2, idx)
        _add_logginginfo(v_item)
        _add_colorinfo(v_item)
        _add_labels(v_item, "Iris")
        _add_marker(
            v_item,
            name=clip.titulo_gancho,
            comment=comentario,
            frame_in=in_f,
            frame_out=in_f,
        )

        # Clipitems de audio estéreo explotado en pistas Mono (A1 y A2)
        for ch_idx, (a_track, a_id) in enumerate(
            ((a_track_1, a1_id), (a_track_2, a2_id)), start=1
        ):
            a_item = ET.SubElement(
                a_track, "clipitem", {"id": a_id, "premiereChannelType": "stereo"}
            )
            ET.SubElement(a_item, "masterclipid").text = master_clip_id
            ET.SubElement(a_item, "name").text = nombre_clip
            ET.SubElement(a_item, "enabled").text = "TRUE"
            ET.SubElement(a_item, "duration").text = str(master_dur_frames)
            _add_rate(a_item, seq_timebase, seq_ntsc)
            ET.SubElement(a_item, "start").text = str(start_f)
            ET.SubElement(a_item, "end").text = str(end_f)
            ET.SubElement(a_item, "in").text = str(in_f)
            ET.SubElement(a_item, "out").text = str(out_f)
            ET.SubElement(a_item, "pproTicksIn").text = str(ticks_in)
            ET.SubElement(a_item, "pproTicksOut").text = str(ticks_out)
            ET.SubElement(a_item, "file", {"id": file_id})
            sourcetrack = ET.SubElement(a_item, "sourcetrack")
            ET.SubElement(sourcetrack, "mediatype").text = "audio"
            ET.SubElement(sourcetrack, "trackindex").text = str(ch_idx)
            _add_link(a_item, v_id, "video", 1, idx)
            _add_link(a_item, a1_id, "audio", 1, idx)
            _add_link(a_item, a2_id, "audio", 2, idx)
            _add_logginginfo(a_item)
            _add_colorinfo(a_item)
            _add_labels(a_item, "Iris")

        marcadores_secuencia.append((clip.titulo_gancho, comentario, start_f))

    ET.SubElement(v_track, "enabled").text = "TRUE"
    ET.SubElement(v_track, "locked").text = "FALSE"

    for ch_idx, a_track in enumerate((a_track_1, a_track_2), start=1):
        ET.SubElement(a_track, "enabled").text = "TRUE"
        ET.SubElement(a_track, "locked").text = "FALSE"
        ET.SubElement(a_track, "outputchannelindex").text = str(ch_idx)

    seq_tc = ET.SubElement(sequence, "timecode")
    _add_rate(seq_tc, seq_timebase, seq_ntsc)
    ET.SubElement(seq_tc, "string").text = "00:00:00:00"
    ET.SubElement(seq_tc, "frame").text = "0"
    ET.SubElement(seq_tc, "displayformat").text = "NDF"
    _add_labels(sequence, "Forest")
    _add_logginginfo(sequence)

    # Marcadores en la secuencia (visibles en la línea de tiempo y panel Marcadores)
    for m_name, m_comment, m_start in marcadores_secuencia:
        _add_marker(
            sequence,
            name=m_name,
            comment=m_comment,
            frame_in=m_start,
            frame_out=m_start,
        )

    ET.indent(xmeml, space="\t")
    xml_body = ET.tostring(xmeml, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + xml_body + "\n"


def exportar_xml_premiere(analisis: AnalisisSesion, destino: Path) -> Path:
    """Exporta secuencia, bins por rol, máster y marcadores en formato FCP7 XML."""
    contenido = construir_xml_premiere(analisis)
    destino.write_text(contenido, encoding="utf-8")
    return destino


def generar_edl_cmx3600(analisis: AnalisisSesion, destino: Path) -> Path:
    """Genera un archivo EDL CMX 3600 para Adobe Premiere Pro."""
    lineas: list[str] = [
        f"TITLE: OSORIO_PASC_{analisis.tipo_pieza.value.upper()}",
        "FCM: NON-DROP FRAME",
        "",
    ]
    rec_cursor = 0.0
    fuente_nombre = Path(analisis.archivo_fuente).name

    for idx, clip in enumerate(analisis.clips, start=1):
        duracion = max(0.0, clip.fin_seg - clip.inicio_seg)
        src_in = _segundos_a_timecode(clip.inicio_seg, FPS)
        src_out = _segundos_a_timecode(clip.fin_seg, FPS)
        rec_in = _segundos_a_timecode(rec_cursor, FPS)
        rec_out = _segundos_a_timecode(rec_cursor + duracion, FPS)
        rec_cursor += duracion

        reel = _reel_name_edl(clip, idx)
        lineas.append(
            f"{idx:03d}  {reel} AA/V  C        {src_in} {src_out} {rec_in} {rec_out}"
        )
        lineas.append(f"* FROM CLIP NAME: {fuente_nombre}")
        lineas.append(
            f"* COMMENT: {clip.id_clip} | {clip.serie_sugerida.value} | "
            f"{clip.provincia_foco.value} | {clip.expediente_pasc or 'SIN_EXP'}"
        )
        lineas.append("")

    destino.write_text("\n".join(lineas), encoding="utf-8")
    return destino


# Alias explícito para el flujo Premiere Pro
exportar_edl_premiere = generar_edl_cmx3600


_SRT_TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})"
)


def _srt_timestamp_a_segundos(ts_match: tuple[str, str, str, str]) -> float:
    hh, mm, ss, ms = (int(v) for v in ts_match)
    return hh * 3600.0 + mm * 60.0 + ss + ms / 1000.0


def _parsear_cues_srt(srt_texto: str, duracion_clip: float) -> list[tuple[float, float, str]]:
    """Extrae cues (inicio_seg, fin_seg, texto) desde SRT o texto plano."""
    limpio = (srt_texto or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not limpio:
        return [(0.0, max(0.5, float(duracion_clip)), "[SIN TRANSCRIPCION - VERIFICAR AUDIO]")]

    bloques = re.split(r"\n\s*\n", limpio)
    cues: list[tuple[float, float, str]] = []
    for bloque in bloques:
        lineas = [ln.strip() for ln in bloque.split("\n") if ln.strip()]
        if not lineas:
            continue
        ts_idx = next((i for i, ln in enumerate(lineas) if _SRT_TIME_RE.search(ln)), None)
        if ts_idx is None:
            continue
        m = _SRT_TIME_RE.search(lineas[ts_idx])
        assert m is not None
        t_ini = _srt_timestamp_a_segundos(m.groups()[0:4])  # type: ignore[arg-type]
        t_fin = _srt_timestamp_a_segundos(m.groups()[4:8])  # type: ignore[arg-type]
        texto = re.sub(r"\s+", " ", " ".join(lineas[ts_idx + 1 :])).strip()
        if texto and t_fin > t_ini:
            cues.append((t_ini, t_fin, texto))

    if cues:
        return cues

    texto_plano = re.sub(r"\s+", " ", limpio).strip()
    return [(0.0, max(0.5, float(duracion_clip)), texto_plano)]


def _dividir_texto_en_frases(texto: str, max_palabras: int, max_chars: int) -> list[str]:
    """Divide texto en cues cortos respetando pausas naturales, comas, puntos, ¿?, ¡! y tildes."""
    texto = re.sub(r"\s+", " ", texto).strip()
    if not texto:
        return []

    # Primero dividir en cláusulas por puntuación fuerte/natural sin perder los signos
    clausulas_raw = re.split(r"(?<=[.!?…,;:])\s+", texto)
    clausulas = [c.strip() for c in clausulas_raw if c.strip()]

    segmentos: list[str] = []
    for clausula in clausulas:
        palabras = clausula.split(" ")
        if len(palabras) <= max_palabras and len(clausula) <= max_chars:
            segmentos.append(clausula)
            continue

        actual: list[str] = []
        for palabra in palabras:
            candidato = " ".join(actual + [palabra]) if actual else palabra
            # No dejar signos de apertura solos al final si podemos evitarlo
            if actual and (
                len(actual) >= max_palabras or len(candidato) > max_chars
            ):
                segmentos.append(" ".join(actual))
                actual = [palabra]
            else:
                actual.append(palabra)
        if actual:
            segmentos.append(" ".join(actual))

    # Fusionar micro-cues de 1 palabra (que no sean oración completa) con el vecino si cabe
    compactos: list[str] = []
    for seg in segmentos:
        if (
            compactos
            and len(seg.split(" ")) == 1
            and not seg.endswith((".", "!", "?", "…"))
            and len((compactos[-1] + " " + seg).split(" ")) <= max_palabras
            and len(compactos[-1] + " " + seg) <= max_chars
        ):
            compactos[-1] = compactos[-1] + " " + seg
        else:
            compactos.append(seg)

    return compactos


def segmentar_srt_dinamico(
    srt_texto: str,
    duracion_clip: float,
    max_palabras: int = 5,
    max_chars: int = 34,
) -> str:
    """Segmenta un SRT (o transcripción) en cues dinámicos cortos para video vertical 9:16.

    - Si un cue supera `max_palabras`, `max_chars` o 3.5s, lo divide respetando
      puntuación española (tildes, comas, puntos, ¿?, ¡!).
    - Reparte el tiempo proporcionalmente según la longitud en caracteres/palabras.
    - Garantiza marcas `HH:MM:SS,mmm` continuas, sin solapamientos y desde `00:00:00,000`.
    """
    dur_total = max(0.5, float(duracion_clip))
    cues_orig = _parsear_cues_srt(srt_texto, dur_total)
    cues_finales: list[tuple[float, float, str]] = []

    for idx_cue, (t_ini, t_fin, texto) in enumerate(cues_orig):
        dur_cue = max(0.1, t_fin - t_ini)
        palabras = texto.split(" ")
        necesita_division = (
            len(palabras) > max_palabras
            or len(texto) > max_chars
            or dur_cue > 3.5
        )
        if not necesita_division:
            cues_finales.append((t_ini, t_fin, texto))
            continue

        partes = _dividir_texto_en_frases(texto, max_palabras=max_palabras, max_chars=max_chars)
        if len(partes) <= 1 and dur_cue <= 3.5:
            cues_finales.append((t_ini, t_fin, texto))
            continue

        # Peso proporcional combinando caracteres y palabras para ritmo de lectura natural
        pesos = [max(1.0, len(p) + 2.0 * len(p.split(" "))) for p in partes]
        suma_pesos = sum(pesos)
        cursor = t_ini
        for idx_p, (parte, peso) in enumerate(zip(partes, pesos)):
            if idx_p == len(partes) - 1:
                fin_p = t_fin
            else:
                fin_p = cursor + dur_cue * (peso / suma_pesos)
                if fin_p <= cursor:
                    fin_p = min(t_fin, cursor + 0.1)
            cues_finales.append((cursor, fin_p, parte))
            cursor = fin_p

    if not cues_finales:
        return ""

    # Normalizar inicio exacto en 00:00:00,000 y continuidad sin solapamientos
    normalizados: list[tuple[float, float, str]] = []
    shift = cues_finales[0][0]
    cursor_norm = 0.0
    for idx_c, (t_ini, t_fin, texto) in enumerate(cues_finales):
        ini = 0.0 if idx_c == 0 else max(cursor_norm, t_ini - shift)
        fin = max(ini + 0.05, t_fin - shift)
        if idx_c == len(cues_finales) - 1:
            fin = max(ini + 0.05, dur_total)
        normalizados.append((ini, fin, texto))
        cursor_norm = fin

    bloques_salida: list[str] = []
    for idx_out, (t_ini, t_fin, texto) in enumerate(normalizados, start=1):
        bloques_salida.append(
            f"{idx_out}\n{_segundos_a_srt(t_ini)} --> {_segundos_a_srt(t_fin)}\n{texto}"
        )
    return "\n\n".join(bloques_salida) + "\n"


def construir_estilo_subtitulos_po() -> dict[str, Any]:
    """Especificación oficial de marca PO para Track Style en Premiere Pro (9:16)."""
    return {
        "schema_version": "1.0",
        "formato_video": "9:16 (1080x1920)",
        "fps": FPS,
        "aplicacion_premiere": (
            "Aplicar como Track Style en el panel Texto / Propiedades de Adobe Premiere Pro "
            "(el formato .srt es texto plano y no incrusta estilos nativos)."
        ),
        "tipografia": {
            "principal": {
                "familia": FUENTE_TITULOS,
                "postscript": FUENTE_TITULOS_POSTSCRIPT,
                "peso": "Bold",
                "uso": "Subtítulos dinámicos, titulares y cifras de fiscalización.",
            },
            "secundaria": {
                "familia": FUENTE_CUERPO,
                "postscript": FUENTE_CUERPO_POSTSCRIPT,
                "peso": "Medium / Regular",
                "uso": "Fichas técnicas y textos de apoyo.",
            },
        },
        "paleta_hex": {
            "off_white": PALETA_HEX["off_white"],
            "deep_brown": PALETA_HEX["deep_brown"],
            "deep_red": PALETA_HEX["deep_red"],
            "deep_green": PALETA_HEX["deep_green"],
            "verde_evidencia": PALETA_HEX["verde_evidencia"],
        },
        "usos_paleta": {
            "#F8F7F3": "Primary Off-White (45%): texto principal sobre fondo oscuro / fondos limpios.",
            "#423626": "Deep Brown (25%): contorno/sombra sobria, titulares secundarios y marcos.",
            "#D32213": "Deep Red (15%): resaltado de palabra clave, alerta y cifras críticas.",
            "#1C2F24": "Deep Green (10%): uso institucional selectivo; evitar verde masivo en prendas por PNP.",
            "#1B7740": "Verde Evidencia (5%): encabezados técnicos, etiquetas de evidencia documental.",
        },
        "proporciones_paleta_pct": {
            "#F8F7F3": 45,
            "#423626": 25,
            "#D32213": 15,
            "#1C2F24": 10,
            "#1B7740": 5,
        },
        "subtitulos_9_16": {
            "max_palabras_por_cue": 5,
            "max_caracteres_por_linea": 34,
            "max_lineas": 2,
            "duracion_objetivo_seg": [1.2, 2.8],
            "color_texto_base": PALETA_HEX["off_white"],
            "color_trazo_o_caja": PALETA_HEX["deep_brown"],
            "alternativa_caja_oscura": f"{PALETA_HEX['deep_green']} (80-90% opacidad)",
            "color_resaltado_clave": PALETA_HEX["deep_red"],
            "ortografia": "Respetar estrictamente tildes, comas, puntos, ¿? y ¡! en español.",
        },
        "regla_marca": (
            "Mantener intacto el isotipo/monograma oficial PO (Cardo / Avenir), "
            "sin alteraciones ni recortes."
        ),
    }


def generar_estilo_subtitulos_po(destino: Path) -> Path:
    """Genera output_viral/estilo_subtitulos_po.json con la guía de estilo oficial PO."""
    destino.write_text(
        json.dumps(construir_estilo_subtitulos_po(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return destino


def generar_srts(analisis: AnalisisSesion, srt_dir: Path) -> list[Path]:
    """Genera un archivo SRT dinámico por clip dentro de output_viral/srt/."""
    srt_dir.mkdir(parents=True, exist_ok=True)
    rutas: list[Path] = []

    for idx, clip in enumerate(analisis.clips, start=1):
        nombre = clip.id_clip or f"clip_{idx:02d}"
        if not nombre.endswith(".srt"):
            nombre = f"{nombre}.srt"
        ruta = srt_dir / nombre
        duracion = max(0.5, clip.fin_seg - clip.inicio_seg)
        texto_base = (
            getattr(clip, "subtitulos_srt", "")
            or clip.transcripcion
            or clip.titulo_gancho
            or ""
        ).strip()
        if not texto_base:
            texto_base = "[SIN TRANSCRIPCION - VERIFICAR AUDIO]"

        srt_dinamico = segmentar_srt_dinamico(
            texto_base,
            duracion_clip=duracion,
            max_palabras=5,
            max_chars=34,
        )
        ruta.write_text(srt_dinamico, encoding="utf-8")
        rutas.append(ruta)

    return rutas


def generar_prompts_broll(analisis: AnalisisSesion, destino: Path) -> Path:
    """Genera prompts_broll.txt con proporciones de marca PO y prompts en inglés."""
    lineas: list[str] = [
        "# PROMPTS B-ROLL — DESPACHO SENADOR PERCY OSORIO (2026-2031)",
        f"# Archivo fuente: {analisis.archivo_fuente}",
        "# Paleta oficial: #F8F7F3 (45%) | #423626 (25%) | #D32213 (15%) | #1C2F24 (10%, evitar verde masivo en prendas por PNP) | #1B7740 (5%)",
        "# Tipografía: Roboto Condensed / Roboto | Monograma PO intacto (Cardo / Avenir)",
        "# Revisión humana obligatoria antes de publicar.",
        "",
    ]
    for clip in analisis.clips:
        lineas.append(
            f"[{clip.id_clip}] {clip.serie_sugerida.value} | "
            f"{clip.provincia_foco.value} | {clip.rol_toma.value}"
        )
        prompt = clip.prompt_broll_en.strip() or (
            "Documentary vertical 9:16 b-roll of public infrastructure inspection "
            f"in {clip.provincia_foco.value}, Peru, natural daylight, neutral tone"
        )
        lineas.append(f"PROMPT_EN: {prompt}")
        lineas.append("")

    destino.write_text("\n".join(lineas), encoding="utf-8")
    return destino


def generar_manifiesto_pasc(analisis: AnalisisSesion, destino: Path) -> Path:
    """Genera manifiesto_pasc.json v2 con trazabilidad, INEI 2025, Ley 29733 y carrusel."""
    from senado_viral.analyzer import obtener_bloque_inei_provincia

    datos_inei = analisis.datos_inei_anclados or obtener_bloque_inei_provincia(
        analisis.provincia_contexto
    )
    clips_carrusel = [
        {
            "id_clip": c.id_clip,
            "serie_editorial": c.serie_sugerida.value,
            "laminas_sugeridas": [
                {"lamina": 1, "rol": "Portada / Gancho con documento", "texto": c.arco_narrativo.gancho_documento or c.titulo_gancho},
                {"lamina": 2, "rol": "Estado oficial / Responsable legal", "texto": c.arco_narrativo.responsable_legal or c.folio_o_fuente_mencionada},
                {"lamina": 3, "rol": "Acción senatorial y seguimiento", "texto": c.arco_narrativo.compromiso_seguimiento or c.arco_narrativo.accion_senador},
            ],
        }
        for c in analisis.clips
        if c.serie_sugerida.value == "OBRAS_BAJO_SEGUIMIENTO"
    ]
    ley_29733_flags = [
        {
            "id_clip": c.id_clip,
            "requiere_anonimizacion_premiere": c.requiere_anonimizacion_premiere,
            "alertas": [
                a.model_dump(mode="json")
                for a in c.alertas_guardrails
                if a.regla == "LEY_29733_DATOS_PERSONALES"
            ],
        }
        for c in analisis.clips
        if c.requiere_anonimizacion_premiere
    ]

    payload: dict[str, Any] = {
        "schema_version": "2.0",
        "estado_revision": "BORRADOR_PENDIENTE_LEGAL",
        "generado_utc": datetime.now(timezone.utc).isoformat(),
        "modelo_utilizado": analisis.modelo_utilizado,
        "flujo_edicion": "Adobe Premiere Pro",
        "archivo_fuente": Path(analisis.archivo_fuente).as_posix(),
        "sha256_fuente": analisis.sha256_fuente,
        "tipo_pieza": analisis.tipo_pieza.value,
        "funcion_senado": analisis.funcion_senado.value,
        "provincia_contexto": analisis.provincia_contexto.value,
        "expediente_pasc": analisis.expediente_pasc,
        "ticket_buzon": analisis.ticket_buzon,
        "requiere_revision_humana": True,
        "datos_inei_anclados": datos_inei,
        "ley_29733_flags": {
            "requiere_anonimizacion_algun_clip": len(ley_29733_flags) > 0,
            "clips_afectados": ley_29733_flags,
        },
        "paleta_hex": PALETA_HEX,
        "proporciones_paleta_pct": {
            "#F8F7F3": 45,
            "#423626": 25,
            "#D32213": 15,
            "#1C2F24": 10,
            "#1B7740": 5,
        },
        "fuentes": {
            "titulos": FUENTE_TITULOS,
            "titulos_postscript": FUENTE_TITULOS_POSTSCRIPT,
            "cuerpo": FUENTE_CUERPO,
            "cuerpo_postscript": FUENTE_CUERPO_POSTSCRIPT,
        },
        "estilo_subtitulos_po": construir_estilo_subtitulos_po(),
        "bins_premiere": BINS_PREMIERE,
        "portal_web_destino": {
            "dominio": "percyosorio.pe",
            "slug_sugerido": sanitizar_slug_ruta(
                f"{analisis.expediente_pasc or analisis.provincia_contexto.value}_{Path(analisis.archivo_fuente).stem}"
            ).lower(),
            "estado_publicacion": "NO_PUBLICAR_SIN_APROBACION_HUMANA",
        },
        "carruseles_obras_bajo_seguimiento": clips_carrusel,
        "total_clips": len(analisis.clips),
        "clips_con_alertas": sum(1 for c in analisis.clips if not c.aprobado_borrador),
        "hallazgos_globales": analisis.hallazgos_globales,
        "clips": [
            {
                **c.model_dump(mode="json"),
                "serie_editorial": c.serie_sugerida.value,
            }
            for c in analisis.clips
        ],
    }
    destino.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return destino


def sanitizar_slug_ruta(texto: str, fallback: str = "SIN_NOMBRE") -> str:
    """Normaliza espacios, tildes y caracteres especiales a '_' para rutas seguras Windows/Premiere."""
    if not texto:
        return fallback
    sin_tildes = (
        unicodedata.normalize("NFKD", texto)
        .encode("ascii", "ignore")
        .decode("ascii")
    )
    limpio = re.sub(r"[^A-Za-z0-9-]+", "_", sin_tildes)
    limpio = re.sub(r"_+", "_", limpio).strip("_-")
    return limpio or fallback


def crear_carpeta_salida(
    output_base: Path,
    video_path: Path | str,
    expediente: str = "",
    fecha: date | datetime | None = None,
    overwrite: bool = False,
    render_karaoke: bool = False,
) -> Path:
    """Crea la ruta de corrida: <output_base>/<YYYY-MM>/<YYYY-MM-DD>_<video>[_<expediente>].

    Crea además las subcarpetas fijas `01_Premiere`, `02_SRT`, `03_Metadata`, `04_Broll`
    (y `05_Karaoke` únicamente si `render_karaoke=True`).
    Si ya existe y `overwrite` es False, añade sufijo `_v2`, `_v3`, etc.
    """
    fecha_ref = fecha.date() if isinstance(fecha, datetime) else (fecha or date.today())
    mes_dir = Path(output_base) / fecha_ref.strftime("%Y-%m")
    nombre_video = sanitizar_slug_ruta(Path(str(video_path)).stem, fallback="VIDEO")
    partes = [fecha_ref.strftime("%Y-%m-%d"), nombre_video]
    if expediente and expediente.strip():
        exp_limpio = sanitizar_slug_ruta(expediente, fallback="")
        if exp_limpio:
            partes.append(exp_limpio)
    base_name = "_".join(partes)

    candidato = mes_dir / base_name
    if not overwrite and candidato.exists():
        version = 2
        while True:
            alternativo = mes_dir / f"{base_name}_v{version}"
            if not alternativo.exists():
                candidato = alternativo
                break
            version += 1

    candidato.mkdir(parents=True, exist_ok=True)
    for sub in ("01_Premiere", "02_SRT", "03_Metadata", "04_Broll"):
        (candidato / sub).mkdir(parents=True, exist_ok=True)
    if render_karaoke:
        (candidato / "05_Karaoke").mkdir(parents=True, exist_ok=True)
    return candidato


def exportar_artefactos_adobe(
    analisis: AnalisisSesion,
    output_dir: Path | None = None,
) -> dict[str, Path]:
    """Exporta entregables para Adobe Premiere Pro en subcarpetas fijas:

    - 01_Premiere/ (secuencia_premiere.xml, cortes_premiere.edl)
    - 02_SRT/      (clip_0X.srt)
    - 03_Metadata/ (analisis_sesion.json, manifiesto_pasc.json, estilo_subtitulos_po.json)
    - 04_Broll/    (prompts_broll.txt)
    (05_Karaoke/ solo se crea cuando se invoca --render-karaoke.)
    """
    run_dir = Path(output_dir) if output_dir else Path(OUTPUT_DIR)
    premiere_dir = run_dir / "01_Premiere"
    srt_dir = run_dir / "02_SRT"
    metadata_dir = run_dir / "03_Metadata"
    broll_dir = run_dir / "04_Broll"
    for d in (premiere_dir, srt_dir, metadata_dir, broll_dir):
        d.mkdir(parents=True, exist_ok=True)

    ruta_analisis = metadata_dir / "analisis_sesion.json"
    ruta_analisis.write_text(
        analisis.model_dump_json(indent=2),
        encoding="utf-8",
    )
    ruta_manifiesto = generar_manifiesto_pasc(analisis, metadata_dir / "manifiesto_pasc.json")
    ruta_estilo = generar_estilo_subtitulos_po(metadata_dir / "estilo_subtitulos_po.json")
    ruta_xml = exportar_xml_premiere(analisis, premiere_dir / "secuencia_premiere.xml")
    ruta_edl = generar_edl_cmx3600(analisis, premiere_dir / "cortes_premiere.edl")
    ruta_srts = generar_srts(analisis, srt_dir)
    ruta_prompts = generar_prompts_broll(analisis, broll_dir / "prompts_broll.txt")

    resultado: dict[str, Path] = {
        "run_dir": run_dir,
        "analisis_sesion": ruta_analisis,
        "manifiesto_pasc": ruta_manifiesto,
        "secuencia_premiere_xml": ruta_xml,
        "cortes_premiere": ruta_edl,
        "estilo_subtitulos_po": ruta_estilo,
        "prompts_broll": ruta_prompts,
        "srt_count": Path(str(len(ruta_srts))),
    }
    if analisis.speech_segments:
        from senado_viral.vad_transcribe import exportar_speech_segments

        ruta_speech = exportar_speech_segments(
            analisis.speech_segments,
            metadata_dir / "speech_segments.json",
            archivo_fuente=analisis.archivo_fuente,
        )
        resultado["speech_segments"] = ruta_speech

    return resultado
