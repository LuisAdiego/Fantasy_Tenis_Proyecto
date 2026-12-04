# Fantasy Tenis

Fantasy de tenis para Masters 1000 y Grand Slams. Cada usuario monta un equipo de 6 tenistas por torneo con un presupuesto de 100 y gana puntos según lo que hagan esos jugadores en pista. Los equipos solo se pueden crear o cambiar hasta que empieza el torneo.

Proyecto de Adquisición y Transmisión de Datos (UPV, Grado en Ciencia de Datos): los datos se **obtienen** de Sofascore (web scraping con Selenium) y del histórico de Jeff Sackmann, se **filtran y homogeneizan**, se **guardan** en SQLite y se **transmiten** a los clientes por un servidor TCP (sockets) y por una API HTTP.

## Cómo encaja todo

```
Sofascore --> fuente_sofascore.py --> filtrado.py --> actualizar.py --> tenis.db (SQLite)
                                                                           |
                                        puntuacion.py / precio.py / fantasy.py (calculan al vuelo)
                                                                           |
                                            servidor.py (TCP, avisos en vivo)      api.py (HTTP)
                                                    |
                                               cliente.py
```

El actualizador, el servidor TCP y la API son procesos distintos que se comunican a través de la base de datos. `iniciar.py` los arranca juntos.

## Instalación y uso

```bash
pip install -r requirements.txt
python iniciar.py            # arranca todo
```

Hace falta Google Chrome para leer Sofascore. En Windows, si Selenium se queda colgado, ejecuta antes `$env:SE_AVOID_STATS="true"` (PowerShell).

`python iniciar.py` arranca la API (http://127.0.0.1:8000, documentación en `/docs`), el servidor TCP (puerto 5000) y el actualizador. Parar: `Ctrl+C`.

**Actualizador.** Sin más argumentos sigue `calendario.py`: fuera de los torneos duerme y no abre Chrome; unos 14 días antes de cada torneo lo da de alta con sus jugadores y precios; durante el torneo busca un partido suyo en Sofascore y consulta cada 15 minutos. Para un torneo concreto: `python iniciar.py --semilla "URL de un partido del torneo"` (o `--partidos URL ...`). Las fechas de `calendario.py` son las del calendario ATP 2027 y se corrigen ahí si cambian.

**Histórico.** `python cargar_atp.py atp_matches_2026.csv` carga los Masters 1000 y Grand Slams del archivo de Sackmann; los demás partidos se descartan y los que no traen estadísticas se marcan y no puntúan.

**Demostración del filtrado**, sin internet: `python demo_filtrado.py` pasa un partido real (`ejemplos/partido_texto.txt`) por el filtro, tal cual y estropeado de cinco formas distintas.

## Archivos

| Archivo | Qué hace |
|---|---|
| `fuente_sofascore.py` | Lee Sofascore con Selenium y lo pasa al formato de la base de datos |
| `filtrado.py` | Qué partidos se descartan y comprobación de que las estadísticas cuadran |
| `actualizar.py` | El actualizador: guarda los partidos terminados que aún no tenía |
| `calendario.py`, `proximo_torneo.py` | Fechas de los torneos y alta de un torneo antes de que empiece |
| `db.py` | Tablas de SQLite y funciones para guardar y leer |
| `puntuacion.py`, `precio.py` | Fórmulas de puntos y de precios |
| `cuentas.py`, `fantasy.py` | Usuarios y sesiones; equipos, presupuesto y candado temporal |
| `servidor.py`, `cliente.py` | Servidor TCP con avisos en vivo y su cliente de línea de comandos |
| `api.py` | API HTTP (FastAPI) |
| `iniciar.py` | Arranca todo con un comando |
| `cargar_atp.py`, `demo_filtrado.py` | Carga del histórico y demostración del filtrado |

## Servidor TCP

Escucha en 127.0.0.1:5000. Cada mensaje es un objeto JSON en una línea, en los dos sentidos; el protocolo completo está al principio de `servidor.py`. Un hilo vigila la base de datos y, cuando el actualizador guarda partidos nuevos, avisa a los clientes suscritos con los partidos y los puntos de su equipo.

```bash
python cliente.py torneos
python cliente.py registro NOMBRE CLAVE
python cliente.py login NOMBRE CLAVE        # guarda el token en token.txt
python cliente.py suscribir TORNEO           # espera avisos (Ctrl+C para salir)
```

## API HTTP

Datos: `/jugadores`, `/torneos`, `/partidos`, `/ranking`, `/torneos/{id}/puntuaciones`, `/torneos/{id}/precios`. Cuentas y juego: `POST /registro`, `POST /login`, `GET|PUT /torneos/{id}/mi-equipo`, `GET /torneos/{id}/clasificacion`, entre otras (todas en `/docs`). Las rutas con sesión usan `Authorization: Bearer <token>`.

## Variables de entorno

- `TENIS_DB`: ruta de la base de datos (por defecto `data/tenis.db`).
- `TENIS_AHORA`: fecha simulada `AAAA-MM-DD` (o `iniciar.py --ahora`), para probar el calendario y el candado de equipos.
- `TENIS_VER_CHROME=1`: muestra Chrome en vez de ejecutarlo oculto.

## Limitaciones conocidas

- Solo funciona en local (127.0.0.1), sin cifrado, y el login no limita los intentos.
- No se han revisado las condiciones de uso de Sofascore; se usa con fines académicos y pocas consultas.
- Los walkovers no puntúan y las retiradas puntúan la victoria pero no los extras que dependen del marcador.
- `puntuacion.py` busca los torneos por nombre: uno que se repita año tras año (p. ej. París) mezclaría sus años.

## Datos

El histórico `atp_matches_2026.csv` es de Jeff Sackmann ([tennis_atp](https://github.com/JeffSackmann/tennis_atp)), con licencia CC BY-NC-SA 4.0.
