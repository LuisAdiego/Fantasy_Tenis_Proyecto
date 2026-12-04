"""Actualizador automático.

Cada cierto tiempo pregunta a una fuente qué partidos han terminado y guarda en
la base de datos los que todavía no tenía. Pensado para dejarlo funcionando
mientras dura un torneo.

Ejemplos:
    python actualizar.py                          # modo automático: sigue el calendario, sin direcciones
    python actualizar.py --semilla "https://www.sofascore.com/...#id:17428229"   # un torneo concreto
    python actualizar.py --partidos "https://www.sofascore.com/...#id:17428229"  # partidos concretos
    python actualizar.py --ciclos 4 --cada 0.05   # prueba rápida: 4 consultas y parar
"""
import argparse
import time
from datetime import date, datetime

import calendario
import db
from fuente_sofascore import FuenteSofascore


def hora():
    return datetime.now().strftime("%H:%M:%S")


def partido_ya_guardado(con, partido_id):
    return con.execute("SELECT 1 FROM partido WHERE id = ?", (partido_id,)).fetchone() is not None


def guardar_partido(con, datos):
    """Guarda un partido completo: torneo, jugadores, partido y estadísticas.

    El orden importa: primero lo que otras tablas referencian (torneo y jugadores)
    y después el partido y sus estadísticas.
    """
    reconciliar_torneo(con, datos["torneo"])
    previa = con.execute("SELECT fecha_inicio FROM torneo WHERE id = ?", (datos["torneo"]["id"],)).fetchone()
    db.guardar(con, "torneo", datos["torneo"])
    for jugador in datos["jugadores"]:
        db.guardar(con, "jugador", jugador)
    db.guardar(con, "partido", datos["partido"])
    for estadistica in datos["estadisticas"]:
        db.guardar(con, "estadistica_partido", estadistica)
    guardar_ranking(con, datos, previa["fecha_inicio"] if previa else None)


def reconciliar_torneo(con, torneo):
    """Enlaza el torneo real que llega de Sofascore con el que dimos de alta antes de que empezase.

    El alta previa (calendario.py) usa un nombre aproximado, y el identificador sale del nombre; el
    torneo de Sofascore tiene su propio nombre, así que sus identificadores pueden no coincidir. Cuando
    llega el primer partido de un torneo que no conocemos, buscamos uno dado de alta de la misma
    categoría, con participantes, SIN partidos todavía y con fecha de inicio a menos de 7 días. Si lo
    hay, sus participantes y los equipos que ya han montado los usuarios pasan al torneo real y el
    provisional se borra. Devuelve el identificador antiguo, o None si no hubo nada que enlazar."""
    if con.execute("SELECT 1 FROM torneo WHERE id = ?", (torneo["id"],)).fetchone():
        return None   # ya lo conocemos
    fila = con.execute(
        "SELECT t.id, t.fecha_inicio FROM torneo t "
        "WHERE t.categoria = ? AND t.id != ? "
        "AND EXISTS (SELECT 1 FROM participante p WHERE p.torneo_id = t.id) "
        "AND NOT EXISTS (SELECT 1 FROM partido m WHERE m.torneo_id = t.id) "
        "AND ABS(julianday(t.fecha_inicio) - julianday(?)) <= 7 "
        "ORDER BY ABS(julianday(t.fecha_inicio) - julianday(?)) LIMIT 1",
        (torneo["categoria"], torneo["id"], torneo["fecha_inicio"], torneo["fecha_inicio"])).fetchone()
    if fila is None:
        return None
    antiguo = fila["id"]
    # Se conserva la fecha más temprana: el candado de equipos no debe abrirse por un desajuste de un día.
    db.guardar(con, "torneo", {**torneo, "fecha_inicio": min(torneo["fecha_inicio"], fila["fecha_inicio"])})
    con.execute("UPDATE participante SET torneo_id = ? WHERE torneo_id = ?", (torneo["id"], antiguo))
    con.execute("UPDATE equipo SET torneo_id = ? WHERE torneo_id = ?", (torneo["id"], antiguo))
    con.execute("DELETE FROM torneo WHERE id = ?", (antiguo,))
    print(f"[{hora()}] Torneo {antiguo} enlazado con {torneo['id']} (participantes y equipos conservados)")
    return antiguo


def guardar_ranking(con, datos, fecha_anterior=None):
    """Guarda el ranking de los jugadores con la fecha de inicio del torneo (así lo buscan
    puntuacion.py y precio.py). Si no lo teníamos, se guarda; si ya había uno, se respeta.

    La fecha de inicio es la del primer partido visto, y puede adelantarse al ir encontrando
    rondas anteriores. Cuando eso pasa, los rankings ya guardados se pasan a la fecha nueva.
    """
    torneo_id = datos["torneo"]["id"]
    fecha = con.execute("SELECT fecha_inicio FROM torneo WHERE id = ?", (torneo_id,)).fetchone()["fecha_inicio"]
    if fecha_anterior and fecha_anterior != fecha:
        con.execute(
            "UPDATE OR IGNORE ranking SET fecha = ? WHERE fecha = ? AND jugador_id IN ("
            "SELECT ganador_id FROM partido WHERE torneo_id = ? "
            "UNION SELECT perdedor_id FROM partido WHERE torneo_id = ?)",
            (fecha, fecha_anterior, torneo_id, torneo_id))
    for fila in datos.get("ranking", []):
        existe = con.execute("SELECT 1 FROM ranking WHERE jugador_id = ? AND fecha = ?",
                             (fila["jugador_id"], fecha)).fetchone()
        if not existe:
            db.guardar(con, "ranking", {**fila, "fecha": fecha})


def actualizar(fuente):
    """Una consulta a la fuente. Devuelve cuántos partidos nuevos se han guardado."""
    nuevos = 0
    con = db.conectar()
    try:
        for datos in fuente.partidos_terminados():
            partido_id = datos["partido"]["id"]
            if partido_ya_guardado(con, partido_id):
                # Un partido terminado ya no cambia, pero puede que se guardase antes de que
                # leyéramos el ranking: se completa y listo.
                guardar_ranking(con, datos)
                con.commit()
                continue
            if not datos["estadisticas"]:
                # Algunas webs marcan el partido como terminado antes de publicar sus
                # estadísticas. No lo guardamos a medias: se reintentará en la próxima consulta.
                print(f"[{hora()}] {partido_id}: terminado, pero sin estadísticas aún; se reintentará")
                continue
            guardar_partido(con, datos)
            con.commit()  # cada partido se guarda entero o no se guarda
            nuevos += 1
    finally:
        con.close()
    return nuevos


def dar_de_alta_si_toca(fecha):
    """Da de alta los torneos del calendario que empiezan pronto (o están en juego) si aún no existen,
    para que se puedan montar equipos con sus precios. No usa Chrome: solo la base de datos."""
    for evento in calendario.eventos_por_dar_de_alta(fecha):
        ya = db.consultar("SELECT 1 FROM torneo WHERE categoria = ? "
                          "AND ABS(julianday(fecha_inicio) - julianday(?)) <= 7", (evento["categoria"], evento["inicio"]))
        if ya:
            continue
        import proximo_torneo
        torneo_id, n, _ = proximo_torneo.registrar(evento["nombre"], date.fromisoformat(evento["inicio"]),
                                                   evento["categoria"], evento["superficie"], evento["jugadores"])
        print(f"[{hora()}] Torneo dado de alta: {evento['nombre']} ({torneo_id}), {n} jugadores")


def bucle_auto(cada, reposo, ciclos=None):
    """Modo automático. Cada vuelta:
      1. da de alta los torneos próximos si hace falta (sin Chrome);
      2. si no hay torneo en juego, duerme `reposo` minutos sin abrir Chrome;
      3. si lo hay, hace una consulta a Sofascore por torneo y duerme `cada` minutos."""
    fuentes = {}
    vuelta = 0
    while ciclos is None or vuelta < ciclos:
        vuelta += 1
        fecha = calendario.hoy()
        try:
            dar_de_alta_si_toca(fecha)
        except Exception as error:
            print(f"[{hora()}] No pude dar de alta el torneo próximo: {error}")
        activos = calendario.eventos_activos(fecha)
        if not activos:
            siguiente = calendario.proximo_evento(fecha)
            cuando = f"{siguiente['nombre']} el {siguiente['inicio']}" if siguiente else "(no quedan en el calendario)"
            print(f"[{hora()}] Sin torneo en juego. Próximo: {cuando}. No abro Chrome.")
            espera = reposo
        else:
            for evento in activos:
                clave = evento["inicio"] + evento["nombre"]
                if clave not in fuentes:
                    fuentes[clave] = FuenteSofascore(evento=evento)
                try:
                    nuevos = actualizar(fuentes[clave])
                    print(f"[{hora()}] {evento['nombre']}: {nuevos} partido(s) nuevo(s)")
                except Exception as error:
                    print(f"[{hora()}] Consulta fallida ({evento['nombre']}): {error}")
            espera = cada
        if ciclos is None or vuelta < ciclos:
            time.sleep(espera * 60)


def main():
    parser = argparse.ArgumentParser(description="Actualiza la base de datos con los partidos terminados.")
    parser.add_argument("--partidos", nargs="*", default=[], help="direcciones de partidos a vigilar")
    parser.add_argument("--semilla", help="dirección de un partido del torneo; se buscan los demás en su «Cuadro»")
    parser.add_argument("--cada", type=float, help="minutos entre consulta y consulta (15 en modo automático, 10 si no)")
    parser.add_argument("--reposo", type=float, default=360,
                        help="(modo automático) minutos entre comprobaciones cuando no hay torneo en juego")
    parser.add_argument("--ciclos", type=int, default=None,
                        help="parar tras este número de consultas (por defecto, no para nunca)")
    args = parser.parse_args()

    db.crear_tablas()
    # Sin direcciones, el programa decide solo qué torneo mirar (calendario.py).
    if not args.partidos and not args.semilla:
        bucle_auto(args.cada or 15, args.reposo, args.ciclos)
        return
    fuente = FuenteSofascore(urls=args.partidos, semilla=args.semilla)
    cada = args.cada or 10

    consulta = 0
    while args.ciclos is None or consulta < args.ciclos:
        consulta += 1
        try:
            nuevos = actualizar(fuente)
            print(f"[{hora()}] Consulta {consulta}: {nuevos} partido(s) nuevo(s)")
        except Exception as error:
            # Un fallo puntual (sin internet, la web no responde...) no debe parar el
            # programa: se anota y se vuelve a intentar en la siguiente consulta.
            print(f"[{hora()}] Consulta {consulta} fallida: {error}")
        if args.ciclos is None or consulta < args.ciclos:
            time.sleep(cada * 60)


if __name__ == "__main__":
    main()
