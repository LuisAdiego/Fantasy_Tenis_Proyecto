"""Fórmula de puntuación del fantasy de tenis (BORRADOR v1).

Convierte lo que hizo un tenista en un partido en puntos fantasy. Todos los
números que se pueden ajustar están en PESOS, arriba del todo: para cambiar la
fórmula basta con tocar esos valores, no el código de abajo.

Uso:
    python puntuacion.py "Madrid Masters"        # clasificación de ese torneo
    python puntuacion.py "Madrid Masters" 20     # las 20 primeras posiciones
    python puntuacion.py                         # lista los torneos disponibles
"""
import math
import re
import sys
from collections import defaultdict

import db

PESOS = {
    # --- Resultado: lo más importante, porque es lo que decide quién avanza ---
    "victoria": 10,                      # puntos por ganar un partido
    "bonus_ronda": {                     # extra por ganar en rondas avanzadas
        "R128": 0, "R64": 1, "R32": 2, "R16": 3, "QF": 5, "SF": 7, "F": 10,
    },
    "victoria_sin_ceder_set": 3,         # extra por ganar sin perder ningún set
    "bonus_campeon": 15,                 # extra por ganar la final, es decir, el torneo
    # --- Rendimiento en pista (necesita estadísticas del partido) ---
    "ace": 0.5,                          # por cada ace
    "doble_falta": -0.5,                 # por cada doble falta
    "break_conseguido": 1,              # por cada saque que le quita al rival
    "break_salvado": 0.25,               # por cada punto de rotura que salva en su saque
    "dominio": 20,                       # multiplica (% de puntos ganados - 50%)
    # --- Extras: premian ganar en circunstancias difíciles ---
    "remontada": 2,                      # gana el partido tras perder el primer set
    "sorpresa_escala": 2,                # bonus por ganar a alguien mejor clasificado...
    "sorpresa_maximo": 5,                # ...con este tope
}

# Un set se escribe así en el marcador: "6-3", "7-6(4)"
PATRON_SET = re.compile(r"^(\d+)-(\d+)(?:\(\d+\))?$")


def sets_ganados(resultado):
    """Del marcador '6-3 3-6 7-6(4)' devuelve (sets del ganador, sets del perdedor)."""
    ganador = perdedor = 0
    for trozo in (resultado or "").split():
        m = PATRON_SET.match(trozo)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > b:
                ganador += 1
            elif b > a:
                perdedor += 1
    return ganador, perdedor


def puntuar(partido, jugador_id, propias, rivales):
    """Puntos de UN jugador en UN partido, desglosados por concepto.

    `propias` son sus estadísticas y `rivales` las de su rival (pueden ser None
    si ese partido no trae estadísticas).
    """
    p = PESOS
    resultado = partido["resultado"] or ""
    desglose = {"resultado": 0.0, "saque": 0.0, "resto": 0.0, "dominio": 0.0, "extras": 0.0}

    # Pasar de ronda por incomparecencia del rival no es haber jugado.
    if "W/O" in resultado:
        return desglose

    gano = partido["ganador_id"] == jugador_id
    if gano:
        desglose["resultado"] += p["victoria"] + p["bonus_ronda"].get(partido["ronda"], 0)
        if partido["ronda"] == "F":
            desglose["resultado"] += p["bonus_campeon"]
        _, sets_perdidos = sets_ganados(resultado)
        # Con una retirada el marcador está incompleto: no se da el extra.
        if sets_perdidos == 0 and "RET" not in resultado:
            desglose["resultado"] += p["victoria_sin_ceder_set"]

        # Remontada: el marcador se escribe desde el punto de vista del ganador,
        # así que si en el primer set el primer número es menor, empezó perdiendo.
        primer_set = PATRON_SET.match(resultado.split()[0]) if resultado.split() else None
        if primer_set and int(primer_set.group(1)) < int(primer_set.group(2)) and "RET" not in resultado:
            desglose["extras"] += p["remontada"]

        # Sorpresa: ganar a alguien con mejor ranking (número más bajo) da puntos.
        # Se usa el cociente porque la diferencia pesa más arriba: ganar al 3 siendo
        # el 40 es mucho más que ganar al 83 siendo el 120.
        rank_ganador, rank_perdedor = partido.get("rank_ganador"), partido.get("rank_perdedor")
        if rank_ganador and rank_perdedor and rank_ganador > rank_perdedor:
            bonus = p["sorpresa_escala"] * math.log2(rank_ganador / rank_perdedor)
            desglose["extras"] += min(bonus, p["sorpresa_maximo"])

    if propias and rivales:
        desglose["saque"] = propias["aces"] * p["ace"] + propias["dobles_faltas"] * p["doble_falta"]

        # Un break es un punto de rotura que el RIVAL tuvo que afrontar y no salvó.
        breaks = rivales["break_points_afrontados"] - rivales["break_points_salvados"]
        desglose["resto"] = (breaks * p["break_conseguido"]
                             + propias["break_points_salvados"] * p["break_salvado"])

        # Puntos ganados al saque + puntos ganados a la devolución, sobre el total jugado.
        al_saque = propias["puntos_ganados_1er"] + propias["puntos_ganados_2o"]
        a_la_devolucion = rivales["puntos_saque"] - rivales["puntos_ganados_1er"] - rivales["puntos_ganados_2o"]
        total = propias["puntos_saque"] + rivales["puntos_saque"]
        if total:
            cuota = (al_saque + a_la_devolucion) / total
            desglose["dominio"] = (cuota - 0.5) * p["dominio"]
    return desglose


def puntuar_torneo(nombre_torneo):
    """Puntos de todos los jugadores de un torneo. Devuelve una lista ordenada."""
    partidos = db.consultar(
        "SELECT p.*, t.categoria FROM partido p JOIN torneo t ON t.id = p.torneo_id "
        "WHERE t.nombre = ? ORDER BY p.id", (nombre_torneo,))
    nombres = {j["id"]: j["nombre"] for j in db.consultar("SELECT id, nombre FROM jugador")}
    estadisticas = {(e["partido_id"], e["jugador_id"]): e
                    for e in db.consultar("SELECT * FROM estadistica_partido")}
    # Ranking de cada jugador cuando empezó el torneo (así lo guarda cargar_atp.py).
    fecha = db.consultar("SELECT fecha_inicio FROM torneo WHERE nombre = ?", (nombre_torneo,))[0]["fecha_inicio"]
    ranking = {r["jugador_id"]: r["posicion"]
               for r in db.consultar("SELECT jugador_id, posicion FROM ranking WHERE fecha = ?", (fecha,))}

    total = defaultdict(lambda: defaultdict(float))
    for partido in partidos:
        partido["rank_ganador"] = ranking.get(partido["ganador_id"])
        partido["rank_perdedor"] = ranking.get(partido["perdedor_id"])
        for jid, rival in ((partido["ganador_id"], partido["perdedor_id"]),
                           (partido["perdedor_id"], partido["ganador_id"])):
            d = puntuar(partido, jid, estadisticas.get((partido["id"], jid)),
                        estadisticas.get((partido["id"], rival)))
            fila = total[jid]
            for clave, valor in d.items():
                fila[clave] += valor
            if "W/O" not in (partido["resultado"] or ""):
                fila["partidos"] += 1

    tabla = []
    for jid, fila in total.items():
        suma = fila["resultado"] + fila["saque"] + fila["resto"] + fila["dominio"] + fila["extras"]
        tabla.append({"jugador": nombres[jid], "jugador_id": jid, "total": suma, **fila})
    return sorted(tabla, key=lambda f: -f["total"])


def main():
    if len(sys.argv) < 2:
        print("Torneos disponibles:")
        for t in db.consultar("SELECT nombre, categoria FROM torneo ORDER BY fecha_inicio"):
            print(f"  {t['nombre']}  ({t['categoria']})")
        return
    nombre = sys.argv[1]
    limite = int(sys.argv[2]) if len(sys.argv) > 2 else 10
    tabla = puntuar_torneo(nombre)
    if not tabla:
        sys.exit(f"No hay partidos del torneo '{nombre}'")
    print(f"{nombre}: {len(tabla)} jugadores\n")
    print(f"{'#':>3} {'Jugador':<24}{'Total':>7}{'Partidos':>9}{'Resultado':>10}{'Saque':>7}{'Breaks':>7}{'Dominio':>8}{'Extras':>7}")
    for i, f in enumerate(tabla[:limite], start=1):
        print(f"{i:>3} {f['jugador']:<24}{f['total']:>7.1f}{int(f['partidos']):>9}"
              f"{f['resultado']:>10.1f}{f['saque']:>7.1f}{f['resto']:>7.1f}{f['dominio']:>8.1f}{f['extras']:>7.1f}")


if __name__ == "__main__":
    main()
