"""API del fantasy de tenis (FastAPI).

Una API es un programa que responde a peticiones por internet (aquí, por HTTP)
devolviendo datos en formato JSON. Esta sirve lo que hay guardado en la base
de datos; la futura web, o cualquier otro programa, podrá consultarla.

Arrancar:  uvicorn api:app --reload
Documentación interactiva (se genera sola):  http://127.0.0.1:8000/docs
"""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

import cuentas
import db
import fantasy
import precio
import puntuacion


@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    # Se ejecuta una vez al arrancar: asegura que las tablas existen.
    db.crear_tablas()
    yield


app = FastAPI(
    title="Fantasy Tenis API",
    description="Jugadores, torneos, partidos, estadísticas, ranking, puntuaciones y precios.",
    lifespan=ciclo_de_vida,
)

# Consulta base de partidos: une partido con torneo y con los dos jugadores
# (JOIN) para devolver nombres en vez de solo identificadores.
SQL_PARTIDOS = """
SELECT p.id, p.torneo_id, t.nombre AS torneo, p.ronda, p.resultado, p.minutos,
       g.id AS ganador_id, g.nombre AS ganador,
       l.id AS perdedor_id, l.nombre AS perdedor
FROM partido p
JOIN torneo t ON t.id = p.torneo_id
JOIN jugador g ON g.id = p.ganador_id
JOIN jugador l ON l.id = p.perdedor_id
"""


@app.get("/")
def inicio():
    return {"mensaje": "Fantasy Tenis API. Mira /docs para ver todos los endpoints."}


@app.get("/jugadores")
def listar_jugadores(
    buscar: str | None = Query(None, description="Texto que debe contener el nombre"),
    limite: int = Query(50, ge=1, le=500),
    desplazamiento: int = Query(0, ge=0),
):
    patron = f"%{buscar}%" if buscar else None
    return db.consultar(
        "SELECT * FROM jugador WHERE (? IS NULL OR nombre LIKE ?) "
        "ORDER BY nombre LIMIT ? OFFSET ?",
        (patron, patron, limite, desplazamiento),
    )


@app.get("/jugadores/{jugador_id}")
def ver_jugador(jugador_id: int):
    filas = db.consultar("SELECT * FROM jugador WHERE id = ?", (jugador_id,))
    if not filas:
        raise HTTPException(status_code=404, detail="Jugador no encontrado")
    return filas[0]


@app.get("/jugadores/{jugador_id}/partidos")
def partidos_de_jugador(jugador_id: int, limite: int = Query(50, ge=1, le=500)):
    """Partidos de un jugador junto con SUS estadísticas en cada uno."""
    return db.consultar(
        "SELECT pa.*, e.aces, e.dobles_faltas, e.puntos_saque, "
        "e.primeros_saques_dentro, e.puntos_ganados_1er, e.puntos_ganados_2o, "
        "e.break_points_salvados, e.break_points_afrontados "
        "FROM (" + SQL_PARTIDOS + ") pa "
        "LEFT JOIN estadistica_partido e "
        "  ON e.partido_id = pa.id AND e.jugador_id = ? "
        "WHERE pa.ganador_id = ? OR pa.perdedor_id = ? "
        "ORDER BY pa.id LIMIT ?",
        (jugador_id, jugador_id, jugador_id, limite),
    )


@app.get("/torneos")
def listar_torneos():
    return db.consultar("SELECT * FROM torneo ORDER BY fecha_inicio DESC")


@app.get("/partidos")
def listar_partidos(
    torneo_id: str | None = Query(None, description="Filtrar por torneo"),
    limite: int = Query(50, ge=1, le=500),
    desplazamiento: int = Query(0, ge=0),
):
    return db.consultar(
        "SELECT * FROM (" + SQL_PARTIDOS + ") "
        "WHERE (? IS NULL OR torneo_id = ?) ORDER BY id LIMIT ? OFFSET ?",
        (torneo_id, torneo_id, limite, desplazamiento),
    )


@app.get("/partidos/{partido_id}")
def ver_partido(partido_id: str):
    """Un partido con las estadísticas de los dos jugadores."""
    filas = db.consultar(SQL_PARTIDOS + " WHERE p.id = ?", (partido_id,))
    if not filas:
        raise HTTPException(status_code=404, detail="Partido no encontrado")
    partido = filas[0]
    partido["estadisticas"] = db.consultar(
        "SELECT e.*, j.nombre AS jugador FROM estadistica_partido e "
        "JOIN jugador j ON j.id = e.jugador_id WHERE e.partido_id = ?",
        (partido_id,),
    )
    return partido


@app.get("/ranking")
def ver_ranking(
    fecha: str | None = Query(None, description="AAAA-MM-DD; por defecto, la más reciente"),
    limite: int = Query(100, ge=1, le=1000),
):
    if fecha is None:
        ultima = db.consultar("SELECT MAX(fecha) AS fecha FROM ranking")[0]["fecha"]
        if ultima is None:
            return []
        fecha = ultima
    return db.consultar(
        "SELECT r.posicion, r.puntos, r.fecha, j.id AS jugador_id, j.nombre "
        "FROM ranking r JOIN jugador j ON j.id = r.jugador_id "
        "WHERE r.fecha = ? ORDER BY r.posicion LIMIT ?",
        (fecha, limite),
    )


def _torneo_o_404(torneo_id: str):
    filas = db.consultar("SELECT * FROM torneo WHERE id = ?", (torneo_id,))
    if not filas:
        raise HTTPException(status_code=404, detail="Torneo no encontrado")
    return filas[0]


@app.get("/torneos/{torneo_id}/puntuaciones")
def puntuaciones_del_torneo(torneo_id: str):
    """Puntos fantasy de cada jugador en el torneo, de mayor a menor (fórmula de puntuacion.py)."""
    torneo = _torneo_o_404(torneo_id)
    tabla = puntuacion.puntuar_torneo(torneo["nombre"])
    return [
        {"jugador_id": f["jugador_id"], "jugador": f["jugador"],
         "total": round(f["total"], 1), "partidos": int(f["partidos"]),
         "resultado": round(f["resultado"], 1), "saque": round(f["saque"], 1),
         "breaks": round(f["resto"], 1), "dominio": round(f["dominio"], 1),
         "extras": round(f["extras"], 1)}
        for f in tabla
    ]


# calcular_precios recorre toda la temporada, así que se guarda el resultado y solo se
# repite cuando cambian los datos (partidos o rankings nuevos).
_cache_precios = {"version": None, "datos": None}


def _precios_actuales():
    version = (db.consultar("SELECT COUNT(*) n FROM partido")[0]["n"],
               db.consultar("SELECT COUNT(*) n FROM ranking")[0]["n"])
    if _cache_precios["version"] != version:
        _cache_precios["datos"] = precio.calcular_precios()
        _cache_precios["version"] = version
    return _cache_precios["datos"]


@app.get("/torneos/{torneo_id}/precios")
def precios_del_torneo(torneo_id: str):
    """Precio de cada jugador ANTES del torneo, y el presupuesto sugerido para montar el equipo."""
    torneo = _torneo_o_404(torneo_id)
    _, precios = _precios_actuales()
    del_torneo = precios.get(torneo["nombre"], {})
    if not del_torneo:
        return {"torneo": torneo["nombre"], "presupuesto": None, "jugadores": [],
                "aviso": "No hay ranking guardado para la fecha de inicio de este torneo, así que no se pueden calcular precios."}
    nombres = {j["id"]: j["nombre"] for j in db.consultar("SELECT id, nombre FROM jugador")}
    presupuesto = precio.PARAMETROS["presupuesto"]
    jugadores = [
        {"jugador_id": jid, "jugador": nombres.get(jid, str(jid)), "ranking": d["ranking"],
         "forma": round(d["forma"], 2), "precio": d["precio"]}
        for jid, d in sorted(del_torneo.items(), key=lambda kv: -kv[1]["precio"])
    ]
    return {"torneo": torneo["nombre"], "presupuesto": presupuesto, "jugadores": jugadores}


# ---------------------------------------------------------------- cuentas y sesión
class Credenciales(BaseModel):
    nombre: str = Field(min_length=1, max_length=40)
    clave: str = Field(min_length=1, max_length=200)


class EquipoEntrada(BaseModel):
    jugadores: list[int] = Field(description="Identificadores de los jugadores elegidos")


def _token(authorization):
    """Saca el token de la cabecera «Authorization: Bearer <token>»."""
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def usuario_opcional(authorization: str | None = Header(None)):
    return cuentas.usuario_de_token(_token(authorization))


def usuario_actual(usuario=Depends(usuario_opcional)):
    """Exige haber iniciado sesión: si no, 401."""
    if usuario is None:
        raise HTTPException(status_code=401, detail="Hay que iniciar sesión",
                            headers={"WWW-Authenticate": "Bearer"})
    return usuario


@app.post("/registro", status_code=201)
def registro(entrada: Credenciales):
    """Crea la cuenta y deja la sesión iniciada: devuelve el token que hay que mandar después."""
    try:
        cuentas.registrar(entrada.nombre, entrada.clave)
        usuario, token = cuentas.iniciar_sesion(entrada.nombre, entrada.clave)
    except cuentas.CuentaNoValida as error:
        raise HTTPException(status_code=409 if "Ya existe" in str(error) else 422, detail=str(error))
    return {"usuario": usuario, "token": token}


@app.post("/login")
def login(entrada: Credenciales):
    try:
        usuario, token = cuentas.iniciar_sesion(entrada.nombre, entrada.clave)
    except cuentas.CuentaNoValida as error:
        raise HTTPException(status_code=401, detail=str(error))
    return {"usuario": usuario, "token": token}


@app.post("/logout", status_code=204)
def logout(authorization: str | None = Header(None), usuario=Depends(usuario_actual)):
    cuentas.cerrar_sesion(_token(authorization))


@app.get("/yo")
def quien_soy(usuario=Depends(usuario_actual)):
    return usuario


@app.get("/usuarios")
def listar_usuarios():
    return db.consultar("SELECT id, nombre FROM usuario ORDER BY nombre")


# ---------------------------------------------------------------- equipos
def _puntos_del_torneo(torneo):
    return {f["jugador_id"]: f["total"] for f in puntuacion.puntuar_torneo(torneo["nombre"])}


def _estado_equipos(torneo):
    return {"abiertos": fantasy.equipos_abiertos(torneo), "fecha_inicio": torneo["fecha_inicio"],
            "presupuesto": precio.PARAMETROS["presupuesto"], "jugadores_por_equipo": fantasy.TAMANO_EQUIPO}


@app.get("/torneos/{torneo_id}/estado")
def estado_del_torneo(torneo_id: str):
    """Si todavía se pueden montar equipos, el presupuesto y el tamaño del equipo."""
    return _estado_equipos(_torneo_o_404(torneo_id))


@app.put("/torneos/{torneo_id}/mi-equipo")
def guardar_mi_equipo(torneo_id: str, entrada: EquipoEntrada, usuario=Depends(usuario_actual)):
    """Crea (o sustituye) el equipo del usuario con sesión, si cumple las reglas del juego."""
    torneo = _torneo_o_404(torneo_id)
    if not fantasy.equipos_abiertos(torneo):
        raise HTTPException(status_code=423, detail=f"El torneo empezó el {torneo['fecha_inicio']}: "
                                                    "ya no se pueden crear ni cambiar equipos")
    _, precios = _precios_actuales()
    del_torneo = precios.get(torneo["nombre"], {})
    if not del_torneo:
        raise HTTPException(status_code=409, detail="Este torneo todavía no tiene precios")
    presupuesto = precio.PARAMETROS["presupuesto"]
    try:
        coste = fantasy.guardar_equipo(usuario["id"], torneo_id, entrada.jugadores, del_torneo, presupuesto)
    except fantasy.EquipoNoValido as error:
        raise HTTPException(status_code=422, detail=str(error))
    return {"coste": coste, "presupuesto": presupuesto}


@app.get("/torneos/{torneo_id}/mi-equipo")
def ver_mi_equipo(torneo_id: str, usuario=Depends(usuario_actual)):
    torneo = _torneo_o_404(torneo_id)
    equipo = fantasy.ver_equipo(usuario["id"], torneo_id, _puntos_del_torneo(torneo))
    if equipo is None:
        raise HTTPException(status_code=404, detail="Todavía no tienes equipo en este torneo")
    return equipo


@app.get("/torneos/{torneo_id}/equipos/{usuario_id}")
def ver_equipo_de_otro(torneo_id: str, usuario_id: int, yo=Depends(usuario_opcional)):
    """El equipo de otro usuario. Hasta que empieza el torneo es secreto (para que nadie copie)."""
    torneo = _torneo_o_404(torneo_id)
    if fantasy.equipos_abiertos(torneo) and (yo is None or yo["id"] != usuario_id):
        raise HTTPException(status_code=403, detail="Los equipos de los demás se ven cuando empieza el torneo")
    equipo = fantasy.ver_equipo(usuario_id, torneo_id, _puntos_del_torneo(torneo))
    if equipo is None:
        raise HTTPException(status_code=404, detail="Este usuario no tiene equipo en el torneo")
    return equipo


@app.get("/torneos/{torneo_id}/clasificacion")
def clasificacion_del_torneo(torneo_id: str):
    """Los usuarios con equipo en el torneo, ordenados por los puntos de su equipo."""
    torneo = _torneo_o_404(torneo_id)
    return fantasy.clasificacion(torneo_id, _puntos_del_torneo(torneo))
