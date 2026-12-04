"""Lanzador único: arranca la API, el servidor TCP y el actualizador con un solo comando.

Los lanza a la vez como procesos independientes, muestra la salida de cada uno con una etiqueta
([api], [servidor] o [actualizador]) y, al pulsar Ctrl+C, los para a todos.

Por qué dos procesos y no uno: la API tiene que estar siempre respondiendo, y el actualizador pasa
minutos esperando a Chrome y a Sofascore. Si fuesen el mismo proceso, la API se quedaría colgada
mientras el actualizador trabaja. Se comunican a través de la base de datos (SQLite).

Ejemplos:
    python iniciar.py                                  # TODO SOLO: calendario, torneo en curso, sin direcciones
    python iniciar.py --semilla "https://www.sofascore.com/es/tennis/match/...#id:17428229"
    python iniciar.py --sin-actualizador               # solo la API (por ejemplo, para enseñar la app)
    python iniciar.py --ahora 2026-10-30               # simula esa fecha (para probar el candado de equipos)
"""
import argparse
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

CARPETA = Path(__file__).parent


def puerto_libre(host, puerto):
    """True si no hay nada escuchando ya en ese puerto."""
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex((host, puerto)) != 0


def lanzar(etiqueta, comando, entorno):
    """Arranca un programa y reenvía su salida línea a línea, con la etiqueta delante."""
    proceso = subprocess.Popen(comando, cwd=CARPETA, env=entorno, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                               errors="replace", bufsize=1)

    def volcar():
        for linea in proceso.stdout:
            print(f"[{etiqueta}] {linea.rstrip()}", flush=True)

    threading.Thread(target=volcar, daemon=True).start()
    return proceso


def esperar_api(url, segundos=20):
    """Espera a que la API responda. Devuelve True si lo hizo a tiempo."""
    limite = time.time() + segundos
    while time.time() < limite:
        try:
            urllib.request.urlopen(url, timeout=2).close()
            return True
        except Exception:
            time.sleep(0.5)
    return False


def parar(procesos):
    for proceso in procesos:
        if proceso.poll() is None:
            proceso.terminate()
    for proceso in procesos:
        try:
            proceso.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proceso.kill()   # no quiso parar a tiempo


def main():
    parser = argparse.ArgumentParser(description="Arranca la API y el actualizador a la vez.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--puerto", type=int, default=8000)
    parser.add_argument("--sin-actualizador", action="store_true", help="arrancar solo la API")
    parser.add_argument("--partidos", nargs="*", default=[], help="direcciones de partidos a vigilar")
    parser.add_argument("--semilla", help="dirección de un partido del torneo")
    parser.add_argument("--cada", type=float, help="minutos entre consulta y consulta del actualizador")
    parser.add_argument("--ciclos", type=int, default=None, help="parar el actualizador tras este número de consultas")
    parser.add_argument("--ahora", help="simular que hoy es esta fecha (AAAA-MM-DD)")
    parser.add_argument("--abrir", action="store_true", help="abrir la documentación de la API en el navegador")
    args = parser.parse_args()
    if not puerto_libre(args.host, args.puerto):
        sys.exit(f"El puerto {args.puerto} ya está ocupado (¿hay otra API arrancada?). "
                 f"Ciérrala o usa --puerto con otro número.")

    # Que lo que imprimen los programas salga al momento y con tildes también en Windows.
    entorno = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    if args.ahora:
        entorno["TENIS_AHORA"] = args.ahora
        print(f"[iniciar] Fecha simulada: {args.ahora}")

    # Se crean las tablas una vez, antes de arrancar nada, para que los dos procesos no compitan.
    sys.path.insert(0, str(CARPETA))
    import db
    db.crear_tablas()

    procesos = {}
    procesos["api"] = lanzar("api", [sys.executable, "-m", "uvicorn", "api:app",
                                     "--host", args.host, "--port", str(args.puerto)], entorno)
    if puerto_libre("127.0.0.1", 5000):
        procesos["servidor"] = lanzar("servidor", [sys.executable, "servidor.py"], entorno)
    if not args.sin_actualizador:
        comando = [sys.executable, "actualizar.py"]
        if args.cada is not None:
            comando += ["--cada", str(args.cada)]
        if args.partidos:
            comando += ["--partidos", *args.partidos]
        if args.semilla:
            comando += ["--semilla", args.semilla]
        if args.ciclos is not None:
            comando += ["--ciclos", str(args.ciclos)]
        procesos["actualizador"] = lanzar("actualizador", comando, entorno)

    url = f"http://{args.host}:{args.puerto}"
    if esperar_api(url + "/"):
        print(f"[iniciar] API lista en {url}   (documentación: {url}/docs)   Ctrl+C para parar todo", flush=True)
        if args.abrir:
            webbrowser.open(url + "/docs")
    else:
        print("[iniciar] La API no ha respondido en 20 segundos; mira los mensajes de [api] por si hay un error.")

    # Si se cierra la terminal o se manda una señal de parada, se hace lo mismo que con Ctrl+C.
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))

    avisado = False
    try:
        while True:
            time.sleep(1)
            if procesos["api"].poll() is not None:
                print(f"[iniciar] La API se ha parado (código {procesos['api'].returncode}); paro todo.")
                break
            act = procesos.get("actualizador")
            if act is not None and act.poll() is not None and not avisado:
                avisado = True
                if act.returncode == 0:
                    print("[iniciar] El actualizador ha terminado; la API sigue en marcha.")
                else:
                    print(f"[iniciar] El actualizador se ha parado con un error (código {act.returncode}); "
                          f"la API sigue en marcha. Mira los mensajes de [actualizador].")
    except KeyboardInterrupt:
        print("\n[iniciar] Parando...", flush=True)
    finally:
        parar(list(procesos.values()))
    print("[iniciar] Todo parado.")


if __name__ == "__main__":
    main()
