"""Demostración del filtrado de datos (sirve para las figuras del informe). No abre Chrome ni internet.

Toma el texto guardado de un partido real de Sofascore (ejemplos/partido_texto.txt) y lo pasa por el mismo
filtro que usa el actualizador, primero tal cual y luego estropeado de cinco formas distintas. Cada línea
«descartado: ...» es la que imprimiría actualizar.py ante un partido así.

Uso:
    python demo_filtrado.py
    python demo_filtrado.py otro_partido.txt
"""
import sys
from pathlib import Path

import db
import filtrado
import fuente_sofascore as fs

ruta = sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "ejemplos" / "partido_texto.txt"
db.crear_tablas()   # Jugadores() consulta la base de datos (puede estar vacía)
URL = "https://www.sofascore.com/es/event/17428199"
with open(ruta, encoding="utf-8") as f:
    original = f.read()
lineas = original.splitlines()


def cambiar(texto, antes, despues):
    assert antes in texto, f"no encuentro «{antes}» en el texto"
    return texto.replace(antes, despues, 1)


def estropear_estadistica(nombre, nuevo):
    """Cambia el valor del jugador de la izquierda de una estadística (la línea anterior a su nombre)."""
    copia = list(lineas)
    inicio = copia.index("TODOS")
    i = next(k for k in range(inicio, len(copia)) if copia[k].strip() == nombre)
    copia[i - 1] = nuevo
    return "\n".join(copia)


competicion = next(l for l in lineas if l.startswith("Tenis, "))
fin = next(l for l in lineas if l.startswith("FT - "))
casos = [
    ("Partido tal como viene de Sofascore", original),
    ("Es de la fase de clasificación", cambiar(original, competicion, competicion.rsplit(", ", 1)[0] + ", Ronda de clasificación 1")),
    ("No es Masters 1000 ni Grand Slam", cambiar(original, competicion, competicion.replace("ATP 1000", "ATP 250"))),
    ("El partido no ha terminado", cambiar(original, fin, "En directo")),
    ("Dato erróneo: más puntos ganados con el 1er saque que primeros saques dentro",
     estropear_estadistica("Puntos con 1er saque", "99/33 (300%)")),
    ("Dato erróneo: más puntos de rotura salvados que afrontados",
     estropear_estadistica("Puntos de quiebre recuperados", "9/2 (450%)")),
]

for titulo, texto in casos:
    print(f"\n{titulo}")
    try:
        datos = fs.parsear_partido(texto, URL, filtrado.Jugadores())
        print(f"    17428199: aceptado ({datos['partido']['ronda']}, {datos['partido']['resultado']}, "
              f"{len(datos['estadisticas'])} filas de estadísticas)")
    except fs.PartidoNoValido as error:
        print(f"    17428199: descartado: {error.motivo}")
