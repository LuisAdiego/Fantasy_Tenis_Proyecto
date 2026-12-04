"""Da de alta un torneo que todavía no ha empezado, para poder montar equipos antes de que empiece.

Solo se puede fichar a los jugadores que juegan el torneo. Como el cuadro suele no estar disponible
hasta unos días antes, hay dos formas de decir quiénes son:
  --jugadores N   los N mejor clasificados según el último ranking conocido (por defecto 56, el
                  tamaño de un Masters pequeño; los de 96 son --jugadores 96, y un Grand Slam 128)
  --lista FICHERO un nombre por línea (la lista oficial de inscritos), tal como aparecen en la base
                  de datos. Los nombres que no se encuentren se muestran para que los revises.
Se puede volver a ejecutar con la lista oficial cuando se publique: sustituye a los participantes.

Los precios se calculan con el último ranking conocido de cada participante. Cuando el torneo empiece
y el actualizador lea sus partidos, se completan los datos y el ranking propio del torneo.

IMPORTANTE: el nombre del torneo tiene que ser EXACTAMENTE el de Sofascore (línea «Competición» de la
página de un partido, p. ej. «Paris, France»), porque el identificador sale de él y así el
actualizador reconoce el mismo torneo.

Uso:
    python proximo_torneo.py --siguiente                     # el próximo del calendario, sin escribir nada más
    python proximo_torneo.py "Paris, France" --fecha 2027-11-01 --jugadores 56
    python proximo_torneo.py "Paris, France" --fecha 2027-11-01 --lista inscritos.txt
"""
import argparse
import sys
from datetime import date

import db
import filtrado
import precio


def torneo_id_de(nombre, inicio):
    return f"SS-{inicio.year}-{filtrado.normalizar_nombre(nombre).replace(' ', '-')}"


def registrar(nombre, inicio, categoria, superficie, jugadores=56, lista=None):
    """Da de alta el torneo y sus participantes. Devuelve (torneo_id, nº de participantes, no encontrados).

    Es lo que hace la línea de comandos de este fichero; está separado para que el actualizador
    automático pueda darlo de alta él solo con los datos del calendario (calendario.py)."""
    torneo_id = torneo_id_de(nombre, inicio)
    db.crear_tablas()

    if lista:
        with open(lista, encoding="utf-8") as f:
            nombres = [l.strip() for l in f if l.strip()]
        por_nombre = {filtrado.normalizar_nombre(j["nombre"]): j["id"]
                      for j in db.consultar("SELECT id, nombre FROM jugador")}
        participantes = [por_nombre[filtrado.normalizar_nombre(n)] for n in nombres
                         if filtrado.normalizar_nombre(n) in por_nombre]
        no_encontrados = [n for n in nombres if filtrado.normalizar_nombre(n) not in por_nombre]
    else:
        ranking = precio.ranking_previo(inicio.isoformat())
        participantes = [j for j, _ in sorted(ranking.items(), key=lambda kv: kv[1])[:jugadores]]
        no_encontrados = []
        if len(participantes) < jugadores:
            print(f"AVISO: solo hay ranking reciente de {len(participantes)} jugadores")

    con = db.conectar()
    try:
        db.guardar(con, "torneo", {"id": torneo_id, "nombre": nombre, "categoria": categoria,
                                   "superficie": superficie, "fecha_inicio": inicio.isoformat()})
        con.execute("DELETE FROM participante WHERE torneo_id = ?", (torneo_id,))
        for j in participantes:
            con.execute("INSERT OR IGNORE INTO participante (torneo_id, jugador_id) VALUES (?, ?)", (torneo_id, j))
        con.commit()
    finally:
        con.close()
    return torneo_id, len(participantes), no_encontrados


def main():
    parser = argparse.ArgumentParser(description="Da de alta un torneo próximo.")
    parser.add_argument("nombre", nargs="?", help="nombre exacto en Sofascore (no hace falta con --siguiente)")
    parser.add_argument("--siguiente", action="store_true",
                        help="dar de alta el próximo torneo del calendario (calendario.py), con sus datos")
    parser.add_argument("--fecha", help="día de inicio, AAAA-MM-DD (el lunes del torneo)")
    parser.add_argument("--categoria", default="Masters 1000", choices=["Masters 1000", "Grand Slam"])
    parser.add_argument("--superficie", default="Hard", choices=["Hard", "Clay", "Grass"])
    parser.add_argument("--jugadores", type=int, default=56, help="cuántos de los mejor clasificados juegan")
    parser.add_argument("--lista", help="fichero con un nombre de jugador por línea (sustituye a --jugadores)")
    args = parser.parse_args()

    if args.siguiente:
        import calendario
        evento = calendario.proximo_evento()
        if evento is None:
            sys.exit("El calendario no tiene más torneos: añade los del año siguiente en calendario.py")
        nombre, inicio = evento["nombre"], date.fromisoformat(evento["inicio"])
        categoria, superficie, jugadores = evento["categoria"], evento["superficie"], evento["jugadores"]
    else:
        if not args.nombre or not args.fecha:
            parser.error("indica el nombre y --fecha, o usa --siguiente")
        nombre, inicio = args.nombre, date.fromisoformat(args.fecha)
        categoria, superficie, jugadores = args.categoria, args.superficie, args.jugadores

    torneo_id, n, no_encontrados = registrar(nombre, inicio, categoria, superficie, jugadores, args.lista)
    print(f"Torneo guardado con el identificador {torneo_id} y {n} participantes")
    if no_encontrados:
        print("No encontré a estos jugadores en la base de datos (revisa el nombre): " + ", ".join(no_encontrados))
    print(f"Precios:  /torneos/{torneo_id}/precios")


if __name__ == "__main__":
    main()
