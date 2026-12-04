"""Fórmula de precio del fantasy de tenis (BORRADOR v1).

El precio de cada jugador se calcula UNA VEZ al inicio de cada torneo y se
mantiene fijo durante todo el torneo (así todos los usuarios tienen el mismo
presupuesto y los mismos precios al montar el equipo).

    precio objetivo = precio base (según su ranking) x factor de forma
    precio nuevo    = mezcla del precio anterior y el precio objetivo

- Precio base: baja con el ranking. El nº 1 es el más caro.
- Factor de forma: compara lo que ha puntuado últimamente con lo que se espera de
  un jugador de su ranking. Si rinde por encima, sube; si rinde por debajo, baja.
  Si ha jugado poco, nos fiamos menos de ese dato.
- Mezcla con el precio anterior: evita saltos bruscos de un torneo a otro.

Los números ajustables están en PARAMETROS.

Uso:
    python precio.py "Madrid Masters"              # precios antes de ese torneo
    python precio.py "Madrid Masters" 20           # los 20 más caros
    python precio.py --jugador Sinner              # cómo evoluciona su precio
    python precio.py --presupuesto "Madrid Masters"
"""
import math
import sys

import db
import puntuacion

PARAMETROS = {
    "presupuesto": 100.0,         # presupuesto FIJO de todos los equipos
    "precio_maximo": 34.0,        # precio (en millones) de un jugador de ranking 1
    "pendiente_ranking": 6.3,     # cuánto baja el precio al empeorar el ranking
    "precio_minimo": 2.5,         # ningún jugador cuesta menos que esto
    "forma_min": 0.8,             # el factor de forma nunca baja de aquí...
    "forma_max": 1.3,             # ...ni sube de aquí
    "sensibilidad_forma": 0.5,    # 1 = la forma sigue al rendimiento 1 a 1; menos = más suave
    "torneos_de_forma": 2,        # cuántos torneos recientes miramos para la forma
    "partidos_minimos": 4,        # con menos partidos que esto, la forma cuenta menos
    "inercia": 0.5,               # 0 = solo manda el objetivo; 1 = el precio no cambia nunca
    "max_dias_ranking": 120,      # para un torneo por empezar se usa el último ranking de cada
                                  # participante, siempre que no tenga más de estos días
    "fraccion_presupuesto": 0.7,  # solo para comprobar la escala: el presupuesto fijo debería rondar
                                  # esta fracción de lo que cuestan los 6 jugadores más caros
}


def precio_base(ranking):
    """Precio según el ranking. Se usa el logaritmo porque la diferencia entre el 1 y el 5
    importa mucho más que entre el 81 y el 85."""
    p = PARAMETROS
    return max(p["precio_minimo"], p["precio_maximo"] - p["pendiente_ranking"] * math.log(ranking))


def ajustar_esperado(historial):
    """Calcula cuántos puntos por partido se espera de un jugador según su ranking.

    Es una recta (y = a + b·ln(ranking)) ajustada con todos los jugadores de los torneos
    con estadísticas. Devuelve una función ranking -> puntos esperados por partido.
    NOTA: se ajusta con toda la temporada, que sirve para calibrar la escala; en la app
    real se reajustaría con los datos de cada momento.
    """
    # Cada jugador pesa tanto como partidos jugó. Sin esto, uno que cae en primera ronda
    # (1 partido) contaría igual que uno que llega a la final (7), y como a un jugador se le
    # mide por TODOS sus partidos, quien llega lejos siempre parecería "por encima de lo esperado".
    xs, ys, ws = [], [], []
    for _, ranking, tabla in historial:
        for fila in tabla:
            r = ranking.get(fila["jugador_id"])
            if r and fila["partidos"]:
                xs.append(math.log(r))
                ys.append(fila["total"] / fila["partidos"])
                ws.append(fila["partidos"])
    peso = sum(ws)
    media_x = sum(w * x for w, x in zip(ws, xs)) / peso
    media_y = sum(w * y for w, y in zip(ws, ys)) / peso
    b = (sum(w * (x - media_x) * (y - media_y) for w, x, y in zip(ws, xs, ys))
         / sum(w * (x - media_x) ** 2 for w, x in zip(ws, xs)))
    a = media_y - b * media_x
    return lambda ranking: max(1.0, a + b * math.log(ranking))


def factor_forma(jugador_id, ranking_actual, recientes, esperado):
    """Cuánto rinde un jugador por encima o por debajo de lo esperado para su ranking."""
    p = PARAMETROS
    puntos = partidos = 0
    for _, _, tabla in recientes:
        for fila in tabla:
            if fila["jugador_id"] == jugador_id:
                puntos += fila["total"]
                partidos += fila["partidos"]
    if not partidos:
        return 1.0, 0
    bruto = (puntos / partidos) / esperado(ranking_actual)
    confianza = min(1.0, partidos / p["partidos_minimos"])
    forma = 1 + confianza * p["sensibilidad_forma"] * (bruto - 1)
    return min(p["forma_max"], max(p["forma_min"], forma)), partidos


def tiene_estadisticas(torneo_id):
    """¿Trae este torneo estadísticas de partido? (Roland Garros, en nuestro CSV, no.)"""
    total = db.consultar("SELECT COUNT(*) n FROM partido WHERE torneo_id = ?", (torneo_id,))[0]["n"]
    con = db.consultar("SELECT COUNT(DISTINCT partido_id) n FROM estadistica_partido WHERE partido_id IN "
                       "(SELECT id FROM partido WHERE torneo_id = ?)", (torneo_id,))[0]["n"]
    return total > 0 and con / total >= 0.5


def ranking_previo(fecha_inicio):
    """El último ranking conocido de cada jugador antes de `fecha_inicio` (sin pasarse de
    `max_dias_ranking` días): {jugador_id: posición}."""
    filas = db.consultar(
        "SELECT r.jugador_id, r.posicion FROM ranking r JOIN ("
        "  SELECT jugador_id, MAX(fecha) AS fecha FROM ranking "
        "  WHERE fecha <= ? AND julianday(?) - julianday(fecha) <= ? GROUP BY jugador_id"
        ") u ON u.jugador_id = r.jugador_id AND u.fecha = r.fecha",
        (fecha_inicio, fecha_inicio, PARAMETROS["max_dias_ranking"]))
    return {f["jugador_id"]: f["posicion"] for f in filas}


def ranking_del_torneo(torneo):
    """Ranking de los jugadores que PUEDEN fichar en este torneo: {jugador_id: posición}.

    Solo se puede fichar a quien juega el torneo:
      - Torneo ya empezado: los jugadores de los que tenemos ranking en su fecha de inicio (los que
        aparecen en sus partidos).
      - Torneo por empezar: los de la lista de participantes (tabla `participante`, que rellena
        proximo_torneo.py), con el último ranking conocido de cada uno.
    """
    propio = {r["jugador_id"]: r["posicion"] for r in db.consultar(
        "SELECT jugador_id, posicion FROM ranking WHERE fecha = ?", (torneo["fecha_inicio"],))}
    if propio:
        return propio
    participantes = {p["jugador_id"] for p in db.consultar(
        "SELECT jugador_id FROM participante WHERE torneo_id = ?", (torneo["id"],))}
    if not participantes:
        return {}
    return {j: r for j, r in ranking_previo(torneo["fecha_inicio"]).items() if j in participantes}


def calcular_precios():
    """Recorre los torneos en orden y calcula los precios de cada jugador antes de cada uno.

    Devuelve (lista de torneos en orden, {nombre_torneo: {jugador_id: datos del precio}}).
    """
    p = PARAMETROS
    torneos = db.consultar("SELECT id, nombre, fecha_inicio FROM torneo ORDER BY fecha_inicio")
    rankings = {t["id"]: ranking_del_torneo(t) for t in torneos}

    # Puntos de cada torneo con estadísticas (los demás no sirven para medir la forma).
    historial_completo = [(t, rankings[t["id"]], puntuacion.puntuar_torneo(t["nombre"]))
                          for t in torneos if tiene_estadisticas(t["id"])]
    esperado = ajustar_esperado(historial_completo)
    puntos_por_torneo = {t["id"]: (t, r, tabla) for t, r, tabla in historial_completo}

    precios, anteriores, vistos = {}, {}, []
    for t in torneos:
        reciente = vistos[-p["torneos_de_forma"]:]
        precios[t["nombre"]] = {}
        for jid, rank in rankings[t["id"]].items():
            base = precio_base(rank)
            forma, partidos = factor_forma(jid, rank, reciente, esperado)
            objetivo = base * forma
            previo = anteriores.get(jid)
            precio = objetivo if previo is None else p["inercia"] * previo + (1 - p["inercia"]) * objetivo
            precio = max(p["precio_minimo"], round(precio, 1))
            precios[t["nombre"]][jid] = {"ranking": rank, "base": base, "forma": forma,
                                         "partidos_forma": partidos, "anterior": previo, "precio": precio}
            anteriores[jid] = precio
        if t["id"] in puntos_por_torneo:
            vistos.append(puntos_por_torneo[t["id"]])
    return torneos, precios


def sugerir_presupuesto(precios_torneo):
    """Presupuesto = una fracción de lo que costaría un equipo con los 6 jugadores más caros."""
    seis_mas_caros = sorted((d["precio"] for d in precios_torneo.values()), reverse=True)[:6]
    return sum(seis_mas_caros), round(sum(seis_mas_caros) * PARAMETROS["fraccion_presupuesto"], 1)


def main():
    args = sys.argv[1:]
    torneos, precios = calcular_precios()
    nombres = {j["id"]: j["nombre"] for j in db.consultar("SELECT id, nombre FROM jugador")}

    if args and args[0] == "--jugador":
        buscado = args[1].lower()
        ids = [i for i, n in nombres.items() if buscado in n.lower()]
        if not ids:
            sys.exit("No encuentro ese jugador")
        for jid in ids[:3]:
            print(nombres[jid])
            for t in torneos:
                d = precios[t["nombre"]].get(jid)
                if d:
                    print(f"  antes de {t['nombre']:<22} ranking {d['ranking']:>3}  base {d['base']:5.1f}  "
                          f"forma x{d['forma']:.2f}  -> precio {d['precio']:5.1f}")
        return

    if args and args[0] == "--presupuesto":
        torneo = args[1]
        coste, presupuesto = sugerir_presupuesto(precios[torneo])
        print(f"Los 6 jugadores más caros de {torneo} cuestan {coste:.1f}.")
        print(f"Presupuesto equivalente al {PARAMETROS['fraccion_presupuesto']:.0%}: {presupuesto}")
        print(f"Presupuesto fijo del juego: {PARAMETROS['presupuesto']}  (si el de arriba se aleja mucho, "
              f"hay que reescalar los precios)")
        return

    if not args:
        print("Torneos disponibles:", ", ".join(t["nombre"] for t in torneos))
        return

    torneo = args[0]
    limite = int(args[1]) if len(args) > 1 else 10
    if torneo not in precios:
        sys.exit(f"No conozco el torneo '{torneo}'")
    print(f"Precios antes de {torneo}\n")
    print(f"{'#':>3} {'Jugador':<24}{'Rank':>5}{'Base':>7}{'Forma':>7}{'Anterior':>9}{'PRECIO':>8}")
    ordenados = sorted(precios[torneo].items(), key=lambda kv: -kv[1]["precio"])
    for i, (jid, d) in enumerate(ordenados[:limite], start=1):
        ant = f"{d['anterior']:.1f}" if d["anterior"] is not None else "-"
        print(f"{i:>3} {nombres[jid]:<24}{d['ranking']:>5}{d['base']:>7.1f}{d['forma']:>7.2f}{ant:>9}{d['precio']:>8.1f}")


if __name__ == "__main__":
    main()
