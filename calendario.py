"""Calendario de los torneos que puntúan (Masters 1000 y Grand Slams) y la lógica de «¿toca mirar?».

Por qué existe: el actualizador gasta mucho (abre Chrome y recorre decenas de páginas). Fuera de un
torneo no hay nada que mirar, así que con este calendario se queda dormido y no abre Chrome.
También sirve para dar de alta el torneo siguiente sin que nadie escriba su nombre y su fecha.

Las fechas son las del calendario ATP 2027 publicado en enero de 2026 y pueden cambiar (la ATP las
ajusta a veces): si un torneo cambia de día, se corrige aquí. `inicio` es el primer día de cuadro
principal (los Masters de 12 días empiezan en miércoles/jueves; el Grand Slam, en domingo o lunes)
y `fin` es la final.

El campo `nombre` es el que usamos al dar de alta el torneo ANTES de que empiece. Los torneos que
trae Sofascore se identifican con su propio nombre; cuando llega el primer partido real,
actualizar.reconciliar_torneo() enlaza uno con otro por categoría y fecha, así que no hace falta que
el nombre coincida letra por letra.
"""
import os
from datetime import date, timedelta

# jugadores = tamaño del cuadro (Masters de 12 días: 96; Monte-Carlo y París: 56; Grand Slam: 128)
EVENTOS = [
    {"nombre": "Australian Open",            "categoria": "Grand Slam",   "superficie": "Hard",  "inicio": "2027-01-17", "fin": "2027-01-31", "jugadores": 128},
    {"nombre": "Indian Wells, United States", "categoria": "Masters 1000", "superficie": "Hard",  "inicio": "2027-03-03", "fin": "2027-03-14", "jugadores": 96},
    {"nombre": "Miami, United States",        "categoria": "Masters 1000", "superficie": "Hard",  "inicio": "2027-03-17", "fin": "2027-03-28", "jugadores": 96},
    {"nombre": "Monte-Carlo, Monaco",         "categoria": "Masters 1000", "superficie": "Clay",  "inicio": "2027-04-04", "fin": "2027-04-11", "jugadores": 56},
    {"nombre": "Madrid, Spain",               "categoria": "Masters 1000", "superficie": "Clay",  "inicio": "2027-04-21", "fin": "2027-05-02", "jugadores": 96},
    {"nombre": "Rome, Italy",                 "categoria": "Masters 1000", "superficie": "Clay",  "inicio": "2027-05-05", "fin": "2027-05-16", "jugadores": 96},
    {"nombre": "Roland Garros",               "categoria": "Grand Slam",   "superficie": "Clay",  "inicio": "2027-05-23", "fin": "2027-06-06", "jugadores": 128},
    {"nombre": "Wimbledon",                   "categoria": "Grand Slam",   "superficie": "Grass", "inicio": "2027-06-28", "fin": "2027-07-11", "jugadores": 128},
    {"nombre": "Toronto, Canada",             "categoria": "Masters 1000", "superficie": "Hard",  "inicio": "2027-08-01", "fin": "2027-08-12", "jugadores": 96},
    {"nombre": "Cincinnati, United States",   "categoria": "Masters 1000", "superficie": "Hard",  "inicio": "2027-08-12", "fin": "2027-08-22", "jugadores": 96},
    {"nombre": "US Open",                     "categoria": "Grand Slam",   "superficie": "Hard",  "inicio": "2027-08-29", "fin": "2027-09-12", "jugadores": 128},
    {"nombre": "Shanghai, China",             "categoria": "Masters 1000", "superficie": "Hard",  "inicio": "2027-10-06", "fin": "2027-10-17", "jugadores": 96},
    {"nombre": "Paris, France",               "categoria": "Masters 1000", "superficie": "Hard",  "inicio": "2027-11-01", "fin": "2027-11-07", "jugadores": 56},
]

DIAS_MARGEN = 1      # se empieza a mirar un día antes de empezar y se sigue un día después de la final
DIAS_PREVIOS = 14    # el torneo se da de alta (jugadores y precios) con esta antelación para poder fichar


def hoy():
    """La fecha de hoy; con TENIS_AHORA (AAAA-MM-DD) se puede simular otra para probar."""
    fijada = os.environ.get("TENIS_AHORA")
    return date.fromisoformat(fijada) if fijada else date.today()


def _fechas(evento):
    return date.fromisoformat(evento["inicio"]), date.fromisoformat(evento["fin"])


def eventos_activos(fecha=None, eventos=None):
    """Los torneos en juego (con un día de margen por cada lado). Casi siempre es uno, pero dos Masters
    seguidos (Toronto y Cincinnati) pueden coincidir un día."""
    fecha = fecha or hoy()
    activos = []
    for evento in eventos or EVENTOS:
        inicio, fin = _fechas(evento)
        if inicio - timedelta(days=DIAS_MARGEN) <= fecha <= fin + timedelta(days=DIAS_MARGEN):
            activos.append(evento)
    return activos


def evento_activo(fecha=None, eventos=None):
    """El primer torneo en juego, o None."""
    activos = eventos_activos(fecha, eventos)
    return activos[0] if activos else None


def proximo_evento(fecha=None, eventos=None):
    """El primer torneo que todavía no ha empezado (None si el calendario se ha acabado)."""
    fecha = fecha or hoy()
    futuros = [e for e in (eventos or EVENTOS) if _fechas(e)[0] > fecha]
    return min(futuros, key=lambda e: _fechas(e)[0], default=None)


def eventos_por_dar_de_alta(fecha=None, eventos=None):
    """Los torneos en juego o que empiezan dentro de DIAS_PREVIOS días o menos."""
    fecha = fecha or hoy()
    lista = eventos_activos(fecha, eventos)
    for evento in eventos or EVENTOS:
        if evento not in lista and 0 < (_fechas(evento)[0] - fecha).days <= DIAS_PREVIOS:
            lista.append(evento)
    return lista


if __name__ == "__main__":
    print(f"Hoy: {hoy()}")
    activo = evento_activo()
    print("En juego:", activo["nombre"] if activo else "ninguno")
    siguiente = proximo_evento()
    if siguiente:
        print(f"Próximo: {siguiente['nombre']} ({siguiente['inicio']})")
