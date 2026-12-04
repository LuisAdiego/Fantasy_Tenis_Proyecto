"""Cuentas de usuario: registro, inicio de sesión y sesiones con token.

Cómo funciona (todo con la biblioteca estándar de Python):
  - La clave NUNCA se guarda: se guarda «sal$hash». El hash es PBKDF2-SHA256, un cálculo lento a
    propósito (muchas vueltas) para que adivinar claves probando una a una sea caro. La sal es un
    texto aleatorio distinto para cada usuario, así dos usuarios con la misma clave no dan el mismo hash.
  - Al iniciar sesión se crea un TOKEN aleatorio y se le da al cliente. En la base de datos solo se
    guarda el hash del token, así que si alguien se llevase la base de datos no podría usar las sesiones.
  - El cliente manda el token en cada petición (cabecera «Authorization: Bearer <token>»).
    El token caduca a los DIAS_SESION días y se invalida al cerrar sesión.
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import db

DIAS_SESION = 7
VUELTAS = 200_000            # coste del hash de la clave
CLAVE_MINIMA = 6


class CuentaNoValida(ValueError):
    """Datos de registro o de inicio de sesión incorrectos; el mensaje dice por qué."""


def _hash_clave(clave, sal):
    return hashlib.pbkdf2_hmac("sha256", clave.encode("utf-8"), bytes.fromhex(sal), VUELTAS).hex()


def _hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _ahora():
    return datetime.now(timezone.utc)


def registrar(nombre, clave):
    """Crea el usuario. Devuelve {"id", "nombre"}; lanza CuentaNoValida si no se puede."""
    nombre = nombre.strip()
    if not nombre:
        raise CuentaNoValida("El nombre no puede estar vacío")
    if len(clave) < CLAVE_MINIMA:
        raise CuentaNoValida(f"La clave tiene que tener al menos {CLAVE_MINIMA} caracteres")
    sal = secrets.token_hex(16)
    guardada = f"{sal}${_hash_clave(clave, sal)}"
    con = db.conectar()
    try:
        try:
            cursor = con.execute("INSERT INTO usuario (nombre, clave) VALUES (?, ?)", (nombre, guardada))
        except Exception as error:   # sqlite3.IntegrityError
            if "UNIQUE" in str(error):
                raise CuentaNoValida("Ya existe un usuario con ese nombre")
            raise
        con.commit()
        return {"id": cursor.lastrowid, "nombre": nombre}
    finally:
        con.close()


def iniciar_sesion(nombre, clave):
    """Comprueba la clave y devuelve (usuario, token). Lanza CuentaNoValida si no coincide."""
    filas = db.consultar("SELECT id, nombre, clave FROM usuario WHERE nombre = ?", (nombre.strip(),))
    fila = filas[0] if filas else None
    # Mensaje igual si falla el nombre o la clave, para no revelar qué usuarios existen.
    error = CuentaNoValida("Nombre o clave incorrectos")
    if not fila or not fila["clave"]:
        # Se hace igualmente un hash para que tarde lo mismo exista o no el usuario.
        _hash_clave(clave, "00" * 16)
        raise error
    sal, esperado = fila["clave"].split("$", 1)
    if not hmac.compare_digest(_hash_clave(clave, sal), esperado):
        raise error
    token = secrets.token_urlsafe(32)
    caduca = (_ahora() + timedelta(days=DIAS_SESION)).isoformat()
    con = db.conectar()
    try:
        con.execute("DELETE FROM sesion WHERE caduca < ?", (_ahora().isoformat(),))   # limpieza
        con.execute("INSERT INTO sesion (token_hash, usuario_id, caduca) VALUES (?, ?, ?)",
                    (_hash_token(token), fila["id"], caduca))
        con.commit()
    finally:
        con.close()
    return {"id": fila["id"], "nombre": fila["nombre"]}, token


def usuario_de_token(token):
    """El usuario al que pertenece el token, o None si no existe o ha caducado."""
    if not token:
        return None
    filas = db.consultar(
        "SELECT u.id, u.nombre FROM sesion s JOIN usuario u ON u.id = s.usuario_id "
        "WHERE s.token_hash = ? AND s.caduca > ?", (_hash_token(token), _ahora().isoformat()))
    return filas[0] if filas else None


def cerrar_sesion(token):
    con = db.conectar()
    try:
        con.execute("DELETE FROM sesion WHERE token_hash = ?", (_hash_token(token),))
        con.commit()
    finally:
        con.close()
