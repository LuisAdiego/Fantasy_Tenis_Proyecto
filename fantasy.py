"""Lógica del fantasy: usuarios, equipos de 6 jugadores y puntos de equipo.

Reglas (las comprueba validar_equipo):
  - Un equipo tiene exactamente TAMANO_EQUIPO jugadores, sin repetir.
  - Los jugadores tienen que tener precio en ese torneo (es decir, ranking).
  - La suma de precios no puede pasar del presupuesto del torneo.
  - Solo se puede montar o cambiar mientras el torneo no haya empezado (equipos_abiertos).
Cada usuario tiene como mucho un equipo por torneo; volver a guardarlo lo sustituye.
Los puntos del equipo son la suma de los puntos del torneo de sus jugadores (puntuacion.py).

Aquí no hay nada de web: api.py solo llama a estas funciones.
"""
import os
from datetime import date

import db

TAMANO_EQUIPO = 6


def hoy():
    """La fecha de hoy. Se puede fijar con la variable de entorno TENIS_AHORA (AAAA-MM-DD) para probar
    o hacer demostraciones con torneos antiguos, sin cambiar el reloj del ordenador."""
    fijada = os.environ.get("TENIS_AHORA")
    return date.fromisoformat(fijada) if fijada else date.today()


def equipos_abiertos(torneo):
    """¿Se pueden todavía montar o cambiar equipos? Solo hasta que empieza el torneo:
    el día de su fecha de inicio ya no."""
    return hoy() < date.fromisoformat(torneo["fecha_inicio"])


class EquipoNoValido(ValueError):
    """El equipo incumple alguna regla; el mensaje dice cuál."""


def validar_equipo(jugadores, precios, presupuesto):
    """Comprueba las reglas y devuelve lo que cuesta el equipo.

    `precios`: {jugador_id: {"precio": ...}} del torneo (lo que devuelve precio.calcular_precios).
    """
    if len(jugadores) != TAMANO_EQUIPO:
        raise EquipoNoValido(f"El equipo tiene que tener {TAMANO_EQUIPO} jugadores (hay {len(jugadores)})")
    if len(set(jugadores)) != len(jugadores):
        raise EquipoNoValido("Hay jugadores repetidos")
    sin_precio = [j for j in jugadores if j not in precios]
    if sin_precio:
        raise EquipoNoValido(f"Jugadores sin precio en este torneo: {sin_precio}")
    coste = round(sum(precios[j]["precio"] for j in jugadores), 1)
    if coste > presupuesto:
        raise EquipoNoValido(f"El equipo cuesta {coste} y el presupuesto es {presupuesto}")
    return coste


def guardar_equipo(usuario_id, torneo_id, jugadores, precios, presupuesto):
    """Valida y guarda el equipo (sustituye al anterior del mismo usuario en ese torneo)."""
    coste = validar_equipo(jugadores, precios, presupuesto)
    con = db.conectar()
    try:
        con.execute("INSERT INTO equipo (usuario_id, torneo_id) VALUES (?, ?) "
                    "ON CONFLICT(usuario_id, torneo_id) DO NOTHING", (usuario_id, torneo_id))
        equipo_id = con.execute("SELECT id FROM equipo WHERE usuario_id = ? AND torneo_id = ?",
                                (usuario_id, torneo_id)).fetchone()["id"]
        con.execute("DELETE FROM equipo_jugador WHERE equipo_id = ?", (equipo_id,))
        for j in jugadores:
            con.execute("INSERT INTO equipo_jugador (equipo_id, jugador_id, precio) VALUES (?, ?, ?)",
                        (equipo_id, j, precios[j]["precio"]))
        con.commit()   # equipo y jugadores se guardan juntos o no se guardan
    finally:
        con.close()
    return coste


def ver_equipo(usuario_id, torneo_id, puntos):
    """El equipo de un usuario con el precio y los puntos de cada jugador. None si no tiene.

    `puntos`: {jugador_id: puntos del torneo}; quien no ha jugado cuenta 0."""
    filas = db.consultar(
        "SELECT j.id AS jugador_id, j.nombre AS jugador, ej.precio "
        "FROM equipo e JOIN equipo_jugador ej ON ej.equipo_id = e.id JOIN jugador j ON j.id = ej.jugador_id "
        "WHERE e.usuario_id = ? AND e.torneo_id = ? ORDER BY ej.precio DESC", (usuario_id, torneo_id))
    if not filas:
        return None
    total = 0.0
    for f in filas:
        bruto = puntos.get(f["jugador_id"], 0.0)
        total += bruto
        f["puntos"] = round(bruto, 1)
    # El total se suma sin redondear (igual que en la clasificación) para que ambos coincidan.
    return {"jugadores": filas,
            "coste": round(sum(f["precio"] for f in filas), 1),
            "puntos": round(total, 1)}


def clasificacion(torneo_id, puntos):
    """Los usuarios con equipo en el torneo, de más a menos puntos."""
    filas = db.consultar(
        "SELECT u.id AS usuario_id, u.nombre AS usuario, ej.jugador_id, ej.precio "
        "FROM equipo e JOIN usuario u ON u.id = e.usuario_id "
        "JOIN equipo_jugador ej ON ej.equipo_id = e.id WHERE e.torneo_id = ?", (torneo_id,))
    por_usuario = {}
    for f in filas:
        u = por_usuario.setdefault(f["usuario_id"], {"usuario_id": f["usuario_id"], "usuario": f["usuario"],
                                                      "coste": 0.0, "puntos": 0.0})
        u["coste"] += f["precio"]
        u["puntos"] += puntos.get(f["jugador_id"], 0.0)
    tabla = sorted(por_usuario.values(), key=lambda u: -u["puntos"])
    for i, u in enumerate(tabla, start=1):
        u["posicion"] = i
        u["coste"], u["puntos"] = round(u["coste"], 1), round(u["puntos"], 1)
    return tabla
