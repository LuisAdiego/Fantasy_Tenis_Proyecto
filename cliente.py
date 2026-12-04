"""Cliente de línea de comandos del fantasy de tenis.

    python cliente.py torneos
    python cliente.py registro NOMBRE CLAVE
    python cliente.py login NOMBRE CLAVE            (guarda el token en token.txt)
    python cliente.py mi-equipo TORNEO
    python cliente.py clasificacion TORNEO
    python cliente.py puntos TORNEO ID [ID ...]     (puntos de jugadores sueltos, sin login)
    python cliente.py suscribir TORNEO              (se queda esperando avisos; Ctrl+C para salir)

TORNEO es el id (p. ej. 2026-1536) o el nombre ("Madrid Masters").
"""
import json
import socket
import sys
from datetime import datetime
from pathlib import Path

HOST, PORT = "127.0.0.1", 5000
FICHERO_TOKEN = Path(__file__).with_name("token.txt")


def token():
    return FICHERO_TOKEN.read_text().strip() if FICHERO_TOKEN.exists() else None


def abrir():
    s = socket.create_connection((HOST, PORT), timeout=10)
    return s, s.makefile("r", encoding="utf-8", newline="\n"), s.makefile("w", encoding="utf-8", newline="\n")


def enviar(w, mensaje):
    w.write(json.dumps(mensaje) + "\n")
    w.flush()


def pedir(mensaje):
    s, r, w = abrir()
    with s:
        enviar(w, mensaje)
        return json.loads(r.readline())


def hora():
    return datetime.now().strftime("%H:%M:%S")


def mostrar_aviso(a):
    print(f"\n[{hora()}] Nuevos partidos en {a['torneo']['nombre']}:")
    for p in a["partidos"]:
        print(f"   {p['ronda']}: {p['ganador']} gana a {p['perdedor']} ({p['resultado']})")
    t = a.get("tu_equipo")
    if t:
        signo = "+" if t["cambio"] >= 0 else ""
        print(f"   Tu equipo: {t['puntos']} puntos ({signo}{t['cambio']}) - posición {t['posicion']}")
        if t["han_jugado"]:
            print(f"   Han jugado: {', '.join(t['han_jugado'])}")


def suscribir(torneo):
    s, r, w = abrir()
    s.settimeout(None)             # esperar avisos sin límite de tiempo
    with s:
        enviar(w, {"cmd": "suscribir", "token": token(), "torneo": torneo})
        respuesta = json.loads(r.readline())
        if not respuesta["ok"]:
            sys.exit(f"Error: {respuesta['error']}")
        print(respuesta["mensaje"], "(Ctrl+C para salir)")
        for linea in r:
            mostrar_aviso(json.loads(linea))
        print("El servidor ha cerrado la conexión")


def main():
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    cmd = a[0]
    try:
        if cmd == "torneos":
            r = pedir({"cmd": "torneos"})
        elif cmd == "registro" and len(a) == 3:
            r = pedir({"cmd": "registro", "nombre": a[1], "clave": a[2]})
        elif cmd == "login" and len(a) == 3:
            r = pedir({"cmd": "login", "nombre": a[1], "clave": a[2]})
            if r["ok"]:
                FICHERO_TOKEN.write_text(r.pop("token"))
                r["mensaje"] = f"sesión iniciada; token guardado en {FICHERO_TOKEN.name}"
        elif cmd == "mi-equipo" and len(a) == 2:
            r = pedir({"cmd": "mi_equipo", "token": token(), "torneo": a[1]})
        elif cmd == "clasificacion" and len(a) == 2:
            r = pedir({"cmd": "clasificacion", "torneo": a[1]})
        elif cmd == "puntos" and len(a) >= 3:
            r = pedir({"cmd": "puntos", "torneo": a[1], "equipo": [int(x) for x in a[2:]]})
        elif cmd == "suscribir" and len(a) == 2:
            return suscribir(a[1])
        else:
            sys.exit(__doc__)
    except ConnectionRefusedError:
        sys.exit("No se puede conectar: ¿está arrancado el servidor (python servidor.py)?")
    except KeyboardInterrupt:
        print("\nSaliendo")
        return
    print(json.dumps(r, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
