"""Filtrado y homogeneización de los datos que llegan de las fuentes.

Aquí están las reglas que deciden si un partido se guarda y cómo se unifica con lo que ya
tenemos. Son funciones puras (no abren webs ni escriben en la base de datos), así que se
pueden probar con datos de ejemplo.

  1. normalizar_nombre / Jugadores: el mismo tenista puede llamarse distinto según la fuente
     («Taylor Fritz», «TAYLOR FRITZ», «Taylor  Fritz»). Se compara el nombre sin tildes,
     mayúsculas ni signos, y si ya existe en la base de datos se reutiliza su identificador.
  2. validar_estadisticas: comprueba que las estadísticas de un partido cuadran entre sí
     (los puntos ganados al saque más a la devolución suman el total, etc.). Si no cuadran,
     el partido no se guarda: es mejor no puntuar a nadie que puntuar con datos mal leídos.
"""
import re
import unicodedata

import db

# Los identificadores de jugadores nuevos empiezan aquí, muy por encima de los del archivo
# histórico (que son menores de 300.000), para que nunca choquen.
PRIMER_ID_NUEVO = 9_000_000

# Sofascore a veces cuenta un punto de más o de menos entre las estadísticas de los dos jugadores
# (en un partido real, los puntos ganados a la devolución de uno diferían en 1 de los que perdía
# el rival al saque). Se tolera esa diferencia pequeña, pero no un error de lectura grande.
TOLERANCIA_PUNTOS = 2


def normalizar_nombre(nombre):
    """'Taylor  Fritz' / 'TAYLOR FRITZ' / 'Táylor Fritz' -> 'taylor fritz'."""
    sin_tildes = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode()
    solo_letras = re.sub(r"[^a-z ]", "", sin_tildes.lower().replace("-", " "))
    return " ".join(solo_letras.split())


class Jugadores:
    """Traduce nombres de jugador a identificadores, reutilizando los que ya están en la base de datos."""

    def __init__(self):
        self.por_nombre = {}
        mayor = PRIMER_ID_NUEVO
        for fila in db.consultar("SELECT id, nombre FROM jugador"):
            self.por_nombre[normalizar_nombre(fila["nombre"])] = fila["id"]
            mayor = max(mayor, fila["id"])
        self.siguiente = mayor + 1
        self.nuevos = []

    def obtener(self, nombre):
        """Devuelve (id, es_nuevo). Si el jugador no existía, le asigna un identificador nuevo."""
        clave = normalizar_nombre(nombre)
        if clave in self.por_nombre:
            return self.por_nombre[clave], False
        self.por_nombre[clave] = self.siguiente
        self.nuevos.append(nombre)
        self.siguiente += 1
        return self.por_nombre[clave], True


def validar_estadisticas(izq, der):
    """Comprueba que las estadísticas de los dos jugadores son coherentes.

    `izq` y `der` son diccionarios con (algunos de) estos números del partido:
    puntos_saque, primeros_saques_dentro, puntos_ganados_1er, puntos_ganados_2o,
    break_points_salvados, break_points_afrontados, puntos_ganados_sacando,
    puntos_totales, puntos_ganados_devolucion, breaks_convertidos.
    Las comprobaciones que necesitan un dato que falta simplemente se saltan.
    Devuelve la lista de problemas encontrados (vacía si todo cuadra).
    """
    problemas = []

    def hay(*claves):
        return all(d.get(c) is not None for d in (izq, der) for c in claves)

    for etiqueta, d in (("izquierda", izq), ("derecha", der)):
        for clave, valor in d.items():
            if valor is not None and valor < 0:
                problemas.append(f"{etiqueta}: {clave} negativo ({valor})")
        if hay("puntos_saque", "primeros_saques_dentro") and d["primeros_saques_dentro"] > d["puntos_saque"]:
            problemas.append(f"{etiqueta}: más primeros saques dentro que puntos al saque")
        if hay("primeros_saques_dentro", "puntos_ganados_1er") and d["puntos_ganados_1er"] > d["primeros_saques_dentro"]:
            problemas.append(f"{etiqueta}: más puntos ganados con el 1er saque que primeros saques dentro")
        if hay("puntos_saque", "primeros_saques_dentro", "puntos_ganados_2o") and \
                d["puntos_ganados_2o"] > d["puntos_saque"] - d["primeros_saques_dentro"]:
            problemas.append(f"{etiqueta}: más puntos ganados con el 2º saque que segundos saques")
        if hay("break_points_salvados", "break_points_afrontados") and \
                d["break_points_salvados"] > d["break_points_afrontados"]:
            problemas.append(f"{etiqueta}: más puntos de rotura salvados que afrontados")
        if hay("puntos_ganados_1er", "puntos_ganados_2o", "puntos_ganados_sacando") and \
                d["puntos_ganados_1er"] + d["puntos_ganados_2o"] != d["puntos_ganados_sacando"]:
            problemas.append(f"{etiqueta}: puntos con 1er + 2º saque no suman los puntos ganados sacando")
        if hay("puntos_ganados_sacando", "puntos_ganados_devolucion", "puntos_totales") and \
                d["puntos_ganados_sacando"] + d["puntos_ganados_devolucion"] != d["puntos_totales"]:
            problemas.append(f"{etiqueta}: puntos sacando + devolviendo no suman el total")

    # Comprobaciones que cruzan a los dos jugadores.
    for (e1, a), (e2, b) in ((("izquierda", izq), ("derecha", der)), (("derecha", der), ("izquierda", izq))):
        # Lo que a gana devolviendo es lo que b pierde sacando.
        if hay("puntos_saque", "puntos_ganados_sacando", "puntos_ganados_devolucion") and \
                abs(a["puntos_ganados_devolucion"] - (b["puntos_saque"] - b["puntos_ganados_sacando"])) > TOLERANCIA_PUNTOS:
            problemas.append(f"{e1}: los puntos ganados a la devolución no cuadran con el saque de {e2}")
        # Los breaks que consigue a son los puntos de rotura que b afrontó y no salvó.
        if a.get("breaks_convertidos") is not None and hay("break_points_afrontados", "break_points_salvados") and \
                a["breaks_convertidos"] != b["break_points_afrontados"] - b["break_points_salvados"]:
            problemas.append(f"{e1}: los breaks convertidos no cuadran con los puntos de rotura de {e2}")
    return problemas
