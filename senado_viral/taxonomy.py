from __future__ import annotations

from enum import Enum


class FuncionSenado(str, Enum):
    """Funciones constitucionales del Senado Bicameral (2026–2031)."""

    FUNCION_LEGISLATIVA = "FUNCION_LEGISLATIVA"
    CONTROL_POLITICO = "CONTROL_POLITICO"
    ACUSACIONES_CONSTITUCIONALES = "ACUSACIONES_CONSTITUCIONALES"
    DESIGNACION_RATIFICACION = "DESIGNACION_RATIFICACION"
    REPRESENTACION = "REPRESENTACION"


class TipoPieza(str, Enum):
    SESION_PLENO = "sesion_pleno"
    SEMANA_REPRESENTACION = "semana_representacion"
    ENTREVISTA_ALCALDE = "entrevista_alcalde"
    TESTIMONIO_VECINAL = "testimonio_vecinal"
    A_ROLL_SENADOR = "a_roll_senador"
    B_ROLL_TERRITORIO = "b_roll_territorio"
    COBERTURA_CRISIS = "cobertura_crisis"


class RolToma(str, Enum):
    A_ROLL_SENADOR = "A_ROLL_SENADOR"
    ENTREVISTA = "ENTREVISTA"
    TESTIMONIO_CIUDADANO = "TESTIMONIO_CIUDADANO"
    B_ROLL_OBRA = "B_ROLL_OBRA"
    EVIDENCIA_DOCUMENTAL = "EVIDENCIA_DOCUMENTAL"

    # Alias de compatibilidad hacia atrás
    A_ROLL = "A_ROLL_SENADOR"
    TESTIMONIO = "TESTIMONIO_CIUDADANO"
    B_ROLL = "B_ROLL_OBRA"
    DOCUMENTO_PLANO = "EVIDENCIA_DOCUMENTAL"
    AMBIENTE = "B_ROLL_OBRA"


class SerieEditorial(str, Enum):
    LO_QUE_PASA_MIENTRAS_SE_ESPERA = "LO_QUE_PASA_MIENTRAS_SE_ESPERA"          # 60s
    OBRAS_BAJO_SEGUIMIENTO = "OBRAS_BAJO_SEGUIMIENTO"                          # carrusel 3 láminas
    PERCY_EXPLICA_LA_LEY = "PERCY_EXPLICA_LA_LEY"                              # 45s
    LAS_RESPUESTAS_PENDIENTES = "LAS_RESPUESTAS_PENDIENTES"                    # tablero mensual
    PERCY_REAL = "PERCY_REAL"
    PERCY_EN_TERRITORIO = "PERCY_EN_TERRITORIO"
    BALANCE_Y_RENDICION = "BALANCE_Y_RENDICION"

    # Alias de compatibilidad hacia atrás
    LO_QUE_PASA = "LO_QUE_PASA_MIENTRAS_SE_ESPERA"
    OBRAS_SEGUIMIENTO = "OBRAS_BAJO_SEGUIMIENTO"
    PERCY_EXPLICA = "PERCY_EXPLICA_LA_LEY"
    RESPUESTAS_PENDIENTES = "LAS_RESPUESTAS_PENDIENTES"
    TERRITORIO_BALANCE = "BALANCE_Y_RENDICION"


SERIE_FORMATO_OFICIAL: dict[SerieEditorial, str] = {
    SerieEditorial.LO_QUE_PASA_MIENTRAS_SE_ESPERA: "Reel vertical 60s",
    SerieEditorial.OBRAS_BAJO_SEGUIMIENTO: "Carrusel de 3 láminas (SE@CE / Contraloría / Estado)",
    SerieEditorial.PERCY_EXPLICA_LA_LEY: "Reel vertical 45s",
    SerieEditorial.LAS_RESPUESTAS_PENDIENTES: "Tablero mensual de respuestas",
    SerieEditorial.PERCY_REAL: "Pieza humana/directa",
    SerieEditorial.PERCY_EN_TERRITORIO: "Cobertura de semana de representación",
    SerieEditorial.BALANCE_Y_RENDICION: "Resumen de rendición de cuentas",
}


class ProvinciaPASC(str, Enum):
    PASCO = "Pasco"
    OXAPAMPA = "Oxapampa"
    DAC = "Daniel Alcides Carrión"
