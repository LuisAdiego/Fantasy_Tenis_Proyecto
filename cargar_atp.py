"""Carga en la base de datos un CSV de partidos de la ATP (formato de Jeff Sackmann).

Lee el archivo (por ejemplo atp_matches_2026.csv) y rellena las tablas jugador,
torneo, partido, estadistica_partido y ranking. Por defecto solo carga Masters 1000
y Grand Slams, que son los torneos del proyecto.

Uso:
    python cargar_atp.py atp_matches_2026.csv
    python cargar_atp.py atp_matches_2026.csv --todos     # también ATP 250/500 y Davis Cup

Se puede ejecutar varias veces con el mismo archivo: no duplica nada.
"""
import argparse
import csv
import sys
from collections import Counter

import db

# Nivel de torneo en el CSV -> nombre que usamos en nuestra tabla `torneo`.
CATEGORIAS = {"G": "Grand Slam", "M": "Masters 1000", "A": "ATP 250/500", "D": "Davis Cup"}


def entero(texto):
    """Convierte un texto a número entero; si está vacío devuelve None (dato que falta)."""
    texto = (texto or "").strip()
    if not texto:
        return None
    return int(float(texto))


def fecha(texto):
    """'20260105' -> '2026-01-05'."""
    return f"{texto[:4]}-{texto[4:6]}-{texto[6:8]}"


def estadisticas(fila, prefijo, partido_id, jugador_id):
    """Estadísticas de un jugador en un partido. 'w_' = ganador, 'l_' = perdedor.

    Devuelve None si el CSV no trae estadísticas de ese partido (por ejemplo, un
    walkover, o un torneo del que no hay datos).
    """
    if not (fila[prefijo + "svpt"] or "").strip():
        return None
    return {
        "partido_id": partido_id,
        "jugador_id": jugador_id,
        "aces": entero(fila[prefijo + "ace"]),
        "dobles_faltas": entero(fila[prefijo + "df"]),
        "puntos_saque": entero(fila[prefijo + "svpt"]),
        "primeros_saques_dentro": entero(fila[prefijo + "1stIn"]),
        "puntos_ganados_1er": entero(fila[prefijo + "1stWon"]),
        "puntos_ganados_2o": entero(fila[prefijo + "2ndWon"]),
        "break_points_salvados": entero(fila[prefijo + "bpSaved"]),
        "break_points_afrontados": entero(fila[prefijo + "bpFaced"]),
    }


def cargar(ruta, todos=False):
    cuenta = Counter()
    db.crear_tablas()
    con = db.conectar()
    try:
        # utf-8-sig quita la marca invisible que Excel añade al principio de algunos CSV.
        with open(ruta, newline="", encoding="utf-8-sig") as f:
            lector = csv.DictReader(f)
            faltan = {"tourney_id", "winner_id", "loser_id", "w_svpt", "l_svpt"} - set(lector.fieldnames or [])
            if faltan:
                sys.exit(f"Este archivo no parece un atp_matches de Sackmann (faltan columnas: {sorted(faltan)})")

            for fila in lector:
                if not todos and fila["tourney_level"] not in ("G", "M"):
                    cuenta["partidos descartados (no son Masters 1000 ni Grand Slam)"] += 1
                    continue

                ganador, perdedor = entero(fila["winner_id"]), entero(fila["loser_id"])
                torneo_id = fila["tourney_id"]
                partido_id = f"{torneo_id}-{fila['match_num']}"

                # Orden importante: primero lo que otras tablas referencian.
                db.guardar(con, "torneo", {
                    "id": torneo_id,
                    "nombre": fila["tourney_name"],
                    "categoria": CATEGORIAS.get(fila["tourney_level"], fila["tourney_level"]),
                    "superficie": fila["surface"] or None,
                    "fecha_inicio": fecha(fila["tourney_date"]),
                })
                for prefijo, jid in (("winner_", ganador), ("loser_", perdedor)):
                    db.guardar(con, "jugador", {
                        "id": jid,
                        "nombre": fila[prefijo + "name"],
                        "pais": fila[prefijo + "ioc"] or None,
                        "mano": fila[prefijo + "hand"] or None,
                    })
                    # El ranking del CSV es el que tenía el jugador cuando empezó el torneo.
                    posicion = entero(fila[prefijo + "rank"])
                    if posicion is not None:
                        db.guardar(con, "ranking", {
                            "jugador_id": jid,
                            "fecha": fecha(fila["tourney_date"]),
                            "posicion": posicion,
                            "puntos": entero(fila[prefijo + "rank_points"]),
                        })
                db.guardar(con, "partido", {
                    "id": partido_id,
                    "torneo_id": torneo_id,
                    "ronda": fila["round"],
                    "ganador_id": ganador,
                    "perdedor_id": perdedor,
                    "resultado": fila["score"],
                    "minutos": entero(fila["minutes"]),
                })
                cuenta["partidos cargados"] += 1

                hay_stats = False
                for prefijo, jid in (("w_", ganador), ("l_", perdedor)):
                    est = estadisticas(fila, prefijo, partido_id, jid)
                    if est:
                        db.guardar(con, "estadistica_partido", est)
                        hay_stats = True
                if not hay_stats:
                    cuenta["partidos cargados SIN estadísticas"] += 1
        con.commit()
    finally:
        con.close()
    return cuenta


def main():
    parser = argparse.ArgumentParser(description="Carga un atp_matches de Sackmann en la base de datos.")
    parser.add_argument("csv", help="ruta del archivo, por ejemplo atp_matches_2026.csv")
    parser.add_argument("--todos", action="store_true", help="cargar también torneos que no son Masters 1000 ni Grand Slam")
    args = parser.parse_args()

    cuenta = cargar(args.csv, todos=args.todos)
    for clave, valor in cuenta.items():
        print(f"{valor:>6}  {clave}")
    print("Base de datos:", db.DB_PATH)


if __name__ == "__main__":
    main()
