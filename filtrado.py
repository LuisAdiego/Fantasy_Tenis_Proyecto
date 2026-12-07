#Desde aqui, redactado a mano y revisado por Claude 5.5 para arreglar fallos.
import re
import unicodedata
import db

PRIMER_ID_NUEVO = 9_000_000
TOLERANCIA_PUNTOS = 2


def normalizar_nombre(nombre):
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

#Desde aqui, redactado con Claude Sonet 5.5 y revisado a mano.
def validar_estadisticas(izq, der):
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
