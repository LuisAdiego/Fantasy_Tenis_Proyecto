"""Capa de base de datos del fantasy de tenis.

Aquí se define dónde se guardan los datos (SQLite, un único archivo) y
qué tablas existen. Todo lo demás (scraper, API, fórmulas) lee y escribe
a través de este módulo, así que da igual de dónde vengan los datos.
"""
import os
import sqlite3
from pathlib import Path

# Archivo de la base de datos. Se puede cambiar con la variable de entorno TENIS_DB.
DB_PATH = Path(os.environ.get("TENIS_DB", Path(__file__).parent / "data" / "tenis.db"))

# Una tabla por "cosa" del mundo real. Se relacionan por identificadores
# (por ejemplo, partido.ganador_id apunta a jugador.id), para no repetir datos.
ESQUEMA = """
CREATE TABLE IF NOT EXISTS jugador (
    id INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL,
    pais TEXT,
    mano TEXT,
    fecha_nacimiento TEXT
);

CREATE TABLE IF NOT EXISTS torneo (
    id TEXT PRIMARY KEY,
    nombre TEXT NOT NULL,
    categoria TEXT,        -- 'Grand Slam' o 'Masters 1000'
    superficie TEXT,
    fecha_inicio TEXT      -- formato AAAA-MM-DD
);

CREATE TABLE IF NOT EXISTS partido (
    id TEXT PRIMARY KEY,
    torneo_id TEXT NOT NULL REFERENCES torneo(id),
    ronda TEXT,
    ganador_id INTEGER NOT NULL REFERENCES jugador(id),
    perdedor_id INTEGER NOT NULL REFERENCES jugador(id),
    resultado TEXT,
    minutos INTEGER
);

-- Una fila por jugador y partido: así cada partido tiene dos filas de estadísticas.
CREATE TABLE IF NOT EXISTS estadistica_partido (
    partido_id TEXT NOT NULL REFERENCES partido(id),
    jugador_id INTEGER NOT NULL REFERENCES jugador(id),
    aces INTEGER,
    dobles_faltas INTEGER,
    puntos_saque INTEGER,
    primeros_saques_dentro INTEGER,
    puntos_ganados_1er INTEGER,
    puntos_ganados_2o INTEGER,
    break_points_salvados INTEGER,
    break_points_afrontados INTEGER,
    PRIMARY KEY (partido_id, jugador_id)
);

CREATE TABLE IF NOT EXISTS ranking (
    jugador_id INTEGER NOT NULL REFERENCES jugador(id),
    fecha TEXT NOT NULL,
    posicion INTEGER NOT NULL,
    puntos INTEGER,
    PRIMARY KEY (jugador_id, fecha)
);

-- Quién va a jugar un torneo que todavía no ha empezado (solo se usa mientras no hay partidos).
CREATE TABLE IF NOT EXISTS participante (
    torneo_id TEXT NOT NULL REFERENCES torneo(id),
    jugador_id INTEGER NOT NULL REFERENCES jugador(id),
    PRIMARY KEY (torneo_id, jugador_id)
);

-- Parte «fantasy»: quién juega, y qué equipo ha montado en cada torneo.
CREATE TABLE IF NOT EXISTS usuario (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL UNIQUE,
    clave TEXT                               -- «sal$hash»: la clave nunca se guarda tal cual
);

CREATE TABLE IF NOT EXISTS sesion (
    token_hash TEXT PRIMARY KEY,             -- se guarda el hash del token, no el token
    usuario_id INTEGER NOT NULL REFERENCES usuario(id),
    caduca TEXT NOT NULL                     -- fecha y hora UTC (ISO)
);

CREATE TABLE IF NOT EXISTS equipo (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id INTEGER NOT NULL REFERENCES usuario(id),
    torneo_id TEXT NOT NULL REFERENCES torneo(id),
    UNIQUE (usuario_id, torneo_id)          -- un equipo por usuario y torneo
);

CREATE TABLE IF NOT EXISTS equipo_jugador (
    equipo_id INTEGER NOT NULL REFERENCES equipo(id),
    jugador_id INTEGER NOT NULL REFERENCES jugador(id),
    precio REAL NOT NULL,                   -- lo que costaba al fichar (los precios son fijos en el torneo)
    PRIMARY KEY (equipo_id, jugador_id)
);
"""

# Columnas que identifican de forma única cada fila de cada tabla.
# Se usan para actualizar una fila en vez de duplicarla si ya existe.
CLAVES = {
    "jugador": ["id"],
    "torneo": ["id"],
    "partido": ["id"],
    "estadistica_partido": ["partido_id", "jugador_id"],
    "ranking": ["jugador_id", "fecha"],
}


def conectar():
    """Abre la conexión a la base de datos (y crea la carpeta si no existe)."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row  # permite leer las filas como diccionarios
    con.execute("PRAGMA foreign_keys = ON")  # comprueba que los identificadores existen
    return con


def crear_tablas():
    """Crea las tablas si todavía no existen. Se puede llamar las veces que haga falta."""
    con = conectar()
    try:
        con.executescript(ESQUEMA)
        # Si la tabla usuario se creó antes de existir las claves, se le añade la columna.
        columnas = [c["name"] for c in con.execute("PRAGMA table_info(usuario)")]
        if "clave" not in columnas:
            con.execute("ALTER TABLE usuario ADD COLUMN clave TEXT")
        con.commit()
    finally:
        con.close()


def guardar(con, tabla, datos):
    """Inserta una fila, o la actualiza si ya existía (lo que se llama un 'upsert').

    Esto es lo que permite que el scraper se ejecute cada pocos minutos sin
    duplicar partidos: si el partido ya está, solo se actualizan sus datos.
    """
    if tabla not in CLAVES:
        raise ValueError(f"Tabla desconocida: {tabla}")
    columnas = list(datos)
    claves = CLAVES[tabla]
    marcas = ", ".join("?" for _ in columnas)
    actualizar = ", ".join(f"{c}=excluded.{c}" for c in columnas if c not in claves)
    accion = f"DO UPDATE SET {actualizar}" if actualizar else "DO NOTHING"
    sql = (
        f"INSERT INTO {tabla} ({', '.join(columnas)}) VALUES ({marcas}) "
        f"ON CONFLICT({', '.join(claves)}) {accion}"
    )
    con.execute(sql, list(datos.values()))


def consultar(sql, parametros=()):
    """Ejecuta una consulta de lectura y devuelve una lista de diccionarios."""
    con = conectar()
    try:
        return [dict(fila) for fila in con.execute(sql, parametros).fetchall()]
    finally:
        con.close()
