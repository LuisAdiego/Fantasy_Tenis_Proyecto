"""Servidor TCP del fantasy de tenis, con avisos en vivo.

Protocolo: cada mensaje es UN objeto JSON en UNA línea (termina en \\n), en los dos sentidos.

  Cliente -> servidor                                  Servidor -> cliente
  {"cmd": "torneos"}                                   {"ok": true, "torneos": [...]}
  {"cmd": "registro", "nombre": .., "clave": ..}       {"ok": true, "usuario": {...}}
  {"cmd": "login", "nombre": .., "clave": ..}          {"ok": true, "usuario": {...}, "token": ".."}
  {"cmd": "mi_equipo", "token": .., "torneo": ..}      {"ok": true, "equipo": {...}}
  {"cmd": "clasificacion", "torneo": ..}               {"ok": true, "clasificacion": [...]}
  {"cmd": "puntos", "torneo": .., "equipo": [ids]}     {"ok": true, "jugadores": [...], "total": ..}
  {"cmd": "suscribir", "token": .., "torneo": ..}      {"ok": true, ...} y, a partir de ahí, el servidor
                                                       EMPUJA avisos {"evento": "partidos_nuevos", ...}
  (cualquier error)                                    {"ok": false, "error": "motivo"}

`torneo` puede ser el id (p. ej. "2026-1536") o el nombre ("Madrid Masters").

Cómo se conecta con el resto del proyecto (todo comparte la base de datos SQLite):
  Sofascore -> fuente_sofascore.py -> actualizar.py -> tenis.db -> ESTE servidor -> clientes
Un hilo vigilante mira la base de datos cada INTERVALO segundos; cuando actualizar.py guarda un
partido nuevo, recalcula los puntos (puntuacion.py, fantasy.py) y avisa por TCP a los clientes
suscritos a ese torneo.

Uso:  python servidor.py            (escucha en 127.0.0.1:5000)
"""
import json
import socket
import threading
import time

import cuentas
import db
import fantasy
import puntuacion

HOST, PORT = "127.0.0.1", 5000
INTERVALO = 2                 # segundos entre mirada y mirada a la base de datos

suscritos = []                # conexiones que esperan avisos
candado = threading.Lock()    # protege la lista `suscritos`


class Conexion:
    """Un cliente conectado. Se lee en su hilo, pero se puede escribir desde otro (el vigilante),
    así que cada envío pasa por un candado para que los mensajes no se mezclen."""

    def __init__(self, sock):
        self.lector = sock.makefile("r", encoding="utf-8", newline="\n")
        self.escritor = sock.makefile("w", encoding="utf-8", newline="\n")
        self.candado = threading.Lock()
        self.suscripcion = None

    def enviar(self, objeto):
        with self.candado:
            self.escritor.write(json.dumps(objeto, ensure_ascii=False) + "\n")
            self.escritor.flush()


# ------------------------------------------------------------------ utilidades
def buscar_torneo(valor):
    filas = db.consultar("SELECT * FROM torneo WHERE id = ? OR nombre = ?", (valor, valor))
    return filas[0] if filas else None


def puntos_de(torneo):
    """{jugador_id: puntos fantasy en ese torneo}"""
    return {f["jugador_id"]: f["total"] for f in puntuacion.puntuar_torneo(torneo["nombre"])}


def error(motivo):
    return {"ok": False, "error": motivo}


def usuario_o_error(msg):
    usuario = cuentas.usuario_de_token(msg.get("token"))
    return usuario, (None if usuario else error("sesión no válida: haz login primero"))


def torneo_o_error(msg):
    torneo = buscar_torneo(msg.get("torneo") or "")
    return torneo, (None if torneo else error(f"el torneo '{msg.get('torneo')}' no existe"))


# ------------------------------------------------------------------ comandos
def cmd_torneos(_msg, _conn):
    filas = db.consultar("SELECT id, nombre, categoria, fecha_inicio FROM torneo ORDER BY fecha_inicio")
    return {"ok": True, "torneos": filas}


def cmd_registro(msg, _conn):
    try:
        usuario = cuentas.registrar(msg.get("nombre") or "", msg.get("clave") or "")
    except cuentas.CuentaNoValida as e:
        return error(str(e))
    return {"ok": True, "usuario": usuario}


def cmd_login(msg, _conn):
    try:
        usuario, token = cuentas.iniciar_sesion(msg.get("nombre") or "", msg.get("clave") or "")
    except cuentas.CuentaNoValida as e:
        return error(str(e))
    return {"ok": True, "usuario": usuario, "token": token}


def cmd_mi_equipo(msg, _conn):
    usuario, e = usuario_o_error(msg)
    if e:
        return e
    torneo, e = torneo_o_error(msg)
    if e:
        return e
    equipo = fantasy.ver_equipo(usuario["id"], torneo["id"], puntos_de(torneo))
    if not equipo:
        return error(f"no tienes equipo en '{torneo['nombre']}'")
    return {"ok": True, "torneo": torneo["nombre"], "equipo": equipo}


def cmd_clasificacion(msg, _conn):
    torneo, e = torneo_o_error(msg)
    if e:
        return e
    return {"ok": True, "torneo": torneo["nombre"],
            "clasificacion": fantasy.clasificacion(torneo["id"], puntos_de(torneo))}


def cmd_puntos(msg, _conn):
    """Puntos de una lista de jugadores sueltos (no hace falta login)."""
    torneo, e = torneo_o_error(msg)
    if e:
        return e
    equipo = msg.get("equipo")
    if not isinstance(equipo, list) or not equipo:
        return error("hace falta 'equipo' (lista de ids de jugador)")
    puntos = puntuacion.puntuar_torneo(torneo["nombre"])
    por_id = {f["jugador_id"]: f for f in puntos}
    nombres = {j["id"]: j["nombre"] for j in db.consultar("SELECT id, nombre FROM jugador")}
    jugadores = [{"jugador_id": jid, "nombre": nombres.get(jid),
                  "puntos": round(por_id[jid]["total"], 1) if jid in por_id else 0.0,
                  "partidos": int(por_id[jid]["partidos"]) if jid in por_id else 0} for jid in equipo]
    return {"ok": True, "torneo": torneo["nombre"], "jugadores": jugadores,
            "total": round(sum(j["puntos"] for j in jugadores), 1)}


def cmd_suscribir(msg, conn):
    usuario, e = usuario_o_error(msg)
    if e:
        return e
    torneo, e = torneo_o_error(msg)
    if e:
        return e
    equipo = fantasy.ver_equipo(usuario["id"], torneo["id"], puntos_de(torneo))
    conn.suscripcion = {"usuario_id": usuario["id"], "torneo_id": torneo["id"],
                        "ultimo": equipo["puntos"] if equipo else 0.0}
    with candado:
        if conn not in suscritos:
            suscritos.append(conn)
    return {"ok": True, "mensaje": f"suscrito a '{torneo['nombre']}': recibirás un aviso por cada partido nuevo",
            "tu_equipo_puntos": equipo["puntos"] if equipo else None}


COMANDOS = {"torneos": cmd_torneos, "registro": cmd_registro, "login": cmd_login, "mi_equipo": cmd_mi_equipo,
            "clasificacion": cmd_clasificacion, "puntos": cmd_puntos, "suscribir": cmd_suscribir}


# ------------------------------------------------------------------ avisos en vivo
def quitar(conn):
    with candado:
        if conn in suscritos:
            suscritos.remove(conn)


def avisar(torneo_id, partidos):
    """Manda a los suscritos a ese torneo los partidos nuevos y cómo queda su equipo."""
    with candado:
        destino = [c for c in suscritos if c.suscripcion["torneo_id"] == torneo_id]
    print(f"[=] {len(partidos)} partido(s) nuevo(s) en {torneo_id}; avisando a {len(destino)} cliente(s)", flush=True)
    if not destino:
        return
    torneo = buscar_torneo(torneo_id)
    puntos = puntos_de(torneo)
    clasificacion = fantasy.clasificacion(torneo_id, puntos)
    jugaron = {p["ganador_id"] for p in partidos} | {p["perdedor_id"] for p in partidos}
    for c in destino:
        s = c.suscripcion
        aviso = {"evento": "partidos_nuevos", "torneo": {"id": torneo_id, "nombre": torneo["nombre"]},
                 "partidos": [{k: p[k] for k in ("id", "ronda", "ganador", "perdedor", "resultado")} for p in partidos]}
        equipo = fantasy.ver_equipo(s["usuario_id"], torneo_id, puntos)
        if equipo:
            aviso["tu_equipo"] = {"puntos": equipo["puntos"], "cambio": round(equipo["puntos"] - s["ultimo"], 1),
                                  "han_jugado": [j["jugador"] for j in equipo["jugadores"] if j["jugador_id"] in jugaron],
                                  "posicion": next((u["posicion"] for u in clasificacion
                                                    if u["usuario_id"] == s["usuario_id"]), None)}
            s["ultimo"] = equipo["puntos"]
        try:
            c.enviar(aviso)
        except (OSError, ValueError):
            quitar(c)


def vigilar():
    """Hilo que mira la base de datos y detecta los partidos que guarda actualizar.py."""
    vistos = {f["id"] for f in db.consultar("SELECT id FROM partido")}
    while True:
        time.sleep(INTERVALO)
        try:
            ids = {f["id"] for f in db.consultar("SELECT id FROM partido")}
            nuevos = sorted(ids - vistos)
            if not nuevos:
                continue
            vistos |= set(nuevos)
            marcas = ",".join("?" for _ in nuevos)
            partidos = db.consultar(
                "SELECT p.id, p.torneo_id, p.ronda, p.resultado, p.ganador_id, p.perdedor_id, "
                "g.nombre AS ganador, l.nombre AS perdedor FROM partido p "
                "JOIN jugador g ON g.id = p.ganador_id JOIN jugador l ON l.id = p.perdedor_id "
                f"WHERE p.id IN ({marcas}) ORDER BY p.id", nuevos)
            por_torneo = {}
            for p in partidos:
                por_torneo.setdefault(p["torneo_id"], []).append(p)
            for torneo_id, lista in por_torneo.items():
                avisar(torneo_id, lista)
        except Exception as e:                    # el vigilante no debe morir por un fallo puntual
            print(f"[!] vigilante: {e}", flush=True)


# ------------------------------------------------------------------ conexiones
def atender(sock, direccion):
    """Un hilo por cliente: lee una línea, contesta una línea, hasta que el cliente se va."""
    print(f"[+] {direccion} conectado", flush=True)
    conn = Conexion(sock)
    try:
        for linea in conn.lector:
            if not linea.strip():
                continue
            try:
                msg = json.loads(linea)
                if not isinstance(msg, dict):
                    respuesta = error("el mensaje debe ser un objeto JSON")
                else:
                    funcion = COMANDOS.get(msg.get("cmd"))
                    respuesta = funcion(msg, conn) if funcion else error(f"comando desconocido: {msg.get('cmd')}")
            except json.JSONDecodeError:
                respuesta = error("el mensaje no es JSON válido")
            except Exception as e:                # un fallo no debe tumbar al servidor
                respuesta = error(f"error interno: {e}")
            conn.enviar(respuesta)
    except (OSError, ValueError):
        pass
    finally:
        quitar(conn)
        sock.close()
        print(f"[-] {direccion} desconectado", flush=True)


def main():
    db.crear_tablas()
    threading.Thread(target=vigilar, daemon=True).start()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as servidor:
        servidor.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        servidor.bind((HOST, PORT))
        servidor.listen()
        print(f"Servidor escuchando en {HOST}:{PORT}", flush=True)
        while True:
            sock, direccion = servidor.accept()
            threading.Thread(target=atender, args=(sock, direccion), daemon=True).start()


if __name__ == "__main__":
    main()
