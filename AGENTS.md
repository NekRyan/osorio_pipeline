# Reglas del proyecto — Osorio Pipeline (Senado 2026–2031)
- SDK obligatorio: `from google import genai` y `from google.genai import types`. Modelo: `gemini-3.8-flash` (configurable vía `GEMINI_MODEL`).
- Entorno local: Python 3.13 en `.venv` (sin Docker en desarrollo local). Ejecución desde Antigravity en VSCode (Cmder solo para Git u operaciones puntuales).
- Flujo oficial de edición: **Adobe Premiere Pro 2026 (26.2.0)** vertical `1080×1920 @ 30 fps` (sin After Effects; no se detecta `AfterFX.exe` ni se genera `armar_reels_ae.jsx`). Molde XML versionado: `templates/referencia_premiere.xml`.
- Ruta oficial de salida (fuera del repositorio): `OUTPUT_DIR` (`D:\Works 2050\PO - Percy Osorio 2031\output_viral`). Cada corrida genera `<YYYY-MM>\<YYYY-MM-DD>_<nombre_video>[_<expediente>]\` (con sufijo `_v2`, `_v3` ante colisión salvo `--overwrite`) y las subcarpetas fijas:
  - `01_Premiere\` (`secuencia_premiere.xml`, `cortes_premiere.edl`)
  - `02_SRT\` (`clip_0X.srt`)
  - `03_Metadata\` (`analisis_sesion.json`, `manifiesto_pasc.json` v2, `estilo_subtitulos_po.json`, `speech_segments.json`, `logs\<video_stem>.log`)
  - `04_Broll\` (`prompts_broll.txt`, y `guia_montaje_campo.json` en `--modo campo`)
  - `05_Karaoke\` (solo se crea si se pasa `--render-karaoke`)
- Estándar diario de subtítulos: **Método 1** (`02_SRT\clip_0X.srt` dinámicos + Track Style `PO_Subtitulos_9x16` basado en `03_Metadata\estilo_subtitulos_po.json` dentro de Adobe Premiere Pro). `senado_viral/karaoke_po.py` (`--render-karaoke`) queda únicamente como herramienta opcional para piezas aprobadas.
- Taxonomía Bicameral (`senado_viral/taxonomy.py`) y Datos Oficiales (`data/anclas_inei_pasco.json` — Compendio Estadístico INEI 2025):
  - `FuncionSenado`: `FUNCION_LEGISLATIVA`, `CONTROL_POLITICO`, `ACUSACIONES_CONSTITUCIONALES`, `DESIGNACION_RATIFICACION`, `REPRESENTACION`.
  - `SerieEditorial`: `LO_QUE_PASA_MIENTRAS_SE_ESPERA` (60s), `OBRAS_BAJO_SEGUIMIENTO` (carrusel 3 láminas), `PERCY_EXPLICA_LA_LEY` (45s), `LAS_RESPUESTAS_PENDIENTES` (tablero mensual), `PERCY_REAL`, `PERCY_EN_TERRITORIO`, `BALANCE_Y_RENDICION`.
  - `RolToma`: `A_ROLL_SENADOR`, `ENTREVISTA`, `TESTIMONIO_CIUDADANO`, `B_ROLL_OBRA`, `EVIDENCIA_DOCUMENTAL`.
  - `ArcoNarrativoPO`: `gancho_documento`, `problema_ciudadano`, `responsable_legal`, `accion_senador`, `compromiso_seguimiento`.
- Guardrails v2 (`senado_viral/guardrails.py`): 5 validadores deterministas que no bloquean la exportación del borrador pero registran `alertas_guardrails` y `severidad`:
  1. Regla de Oro de Competencia (GORE, Ministerios y Municipios ejecutan).
  2. Régimen de Verbos Reales (no atribuir obra/logro sin acto oficial adjunto).
  3. Protección de Datos Personales — **Ley N° 29733** (DNI contextualizado, teléfonos peruanos `+51`/`9XXXXXXXX`, correos, domicilios → `requiere_anonimizacion_premiere: true`).
  4. Protocolo de Crisis/Seguridad (tono sobrio y plantilla oficial `SE SUSPENDE LA AUDIENCIA POR RAZONES DE SEGURIDAD. LA FISCALIZACIÓN NO SE DETIENE.`).
  5. Trazabilidad determinista (`expediente_pasc` y `ticket_buzon` solo desde CLI o `""`).
- Módulos enterprise adicionales:
  - `senado_viral/logging_setup.py`: logging stdlib (`StreamHandler` + `RotatingFileHandler` en `03_Metadata\logs\<video_stem>.log`).
  - `senado_viral/vad_transcribe.py`: detección de silencios ligera con FFmpeg `silencedetect` (sin Whisper ni Torch), `speech_segments.json` y `ajustar_bordes_a_silencio()`.
  - Modo dual en `main.py`: `--modo sesion` (por defecto, video único con Gemini + `--resume` caché SHA-256) y `--modo campo` (carpeta multi-clip clasificada por `RolToma` + `04_Broll\guia_montaje_campo.json`).
  - `senado_viral/watcher.py`: worker con `watchdog` sobre `WATCH_INPUT_DIR` que verifica estabilidad de tamaño (2 lecturas iguales separadas por 2 s) y liberación de file lock en Windows (`open(path, "rb+")`) antes de procesar y mover a `WATCH_PROCESSED_DIR`.
- Identidad visual: Off-White `#F8F7F3` (45%), Deep Brown `#423626` (25%), Deep Red `#D32213` (15%), Deep Green `#1C2F24` (10% — evitar verde masivo en prendas por PNP), Verde Evidencia `#1B7740` (5%). Fuentes: `Roboto Condensed` y `Roboto`. Monograma PO intacto (`Cardo` / `Avenir`).
- Regla legal: nunca redactar ni validar ganchos que atribuyan ejecución de obra o culpabilidad penal firme al Senador.
- Revisión humana obligatoria antes de publicar.
