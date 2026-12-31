from __future__ import annotations

from enum import Enum


class TipoPieza(str, Enum):
    SESION_PLENO = "sesion_pleno"
    SEMANA_REPRESENTACION = "semana_representacion"
    ENTREVISTA_ALCALDE = "entrevista_alcalde"
    TESTIMONIO_VECINAL = "testimonio_vecinal"
    A_ROLL_SENADOR = "a_roll_senador"
    B_ROLL_TERRITORIO = "b_roll_territorio"
    COBERTURA_CRISIS = "cobertura_crisis"


class RolToma(str, Enum):
    A_ROLL = "A_ROLL"
    B_ROLL = "B_ROLL"
    ENTREVISTA = "ENTREVISTA"
    TESTIMONIO = "TESTIMONIO"
    DOCUMENTO_PLANO = "DOCUMENTO_PLANO"
    AMBIENTE = "AMBIENTE"


class SerieEditorial(str, Enum):
    LO_QUE_PASA = "LO_QUE_PASA_MIENTRAS_SE_ESPERA"
    OBRAS_SEGUIMIENTO = "OBRAS_BAJO_SEGUIMIENTO"
    PERCY_EXPLICA = "PERCY_EXPLICA_LA_LEY"
    RESPUESTAS_PENDIENTES = "RESPUESTAS_PENDIENTES"
    TERRITORIO_BALANCE = "TERRITORIO_BALANCE"


class ProvinciaPASC(str, Enum):
    PASCO = "Pasco"
    OXAPAMPA = "Oxapampa"
    DAC = "Daniel Alcides Carrión"