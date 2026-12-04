"""Fuente de datos REAL: lee partidos terminados de Sofascore con Selenium.

Ofrece partidos_terminados(), que devuelve partidos con este formato (el resto del programa
no necesita saber de dónde vienen):

    {"torneo": {...}, "jugadores": [{...}, {...}], "partido": {...}, "estadisticas": [{...}, {...}]}

Se divide en dos mitades, para poder probar la primera sin abrir ninguna web:

  1. parsear_partido(texto, url, jugadores): funciones puras. Reciben el TEXTO visible de la
     página de un partido y devuelven el partido en nuestro formato, o lanzan PartidoNoValido
     explicando por qué se descarta (no es Masters 1000, no ha terminado, estadísticas que no
     cuadran...). Aquí vive el filtrado.
  2. FuenteSofascore: abre Chrome con Selenium, carga cada partido, cierra el aviso de cookies,
     lee el texto y se lo pasa a parsear_partido.

Prueba sin internet, con el texto de una página de partido guardado en un archivo:
    python fuente_sofascore.py ejemplos/partido_texto.txt "https://www.sofascore.com/...#id:17428229"
"""
import json
import os
import re
import sys
import time
from datetime import date

import calendario
import db
import filtrado

# ---- Cómo traducimos los textos de Sofascore a los valores de nuestra base de datos ----
CATEGORIAS = {"ATP 1000": "Masters 1000"}          # además, cualquier texto con «Grand Slam»
SUPERFICIES = {"Dura indoor": "Hard", "Dura outdoor": "Hard", "Dura": "Hard",
               "Tierra batida": "Clay", "Tierra": "Clay", "Hierba": "Grass"}
RONDAS = {"Final": "F", "Semifinal": "SF", "Semifinales": "SF", "Cuartos de final": "QF",
          "Octavos de final": "R16", "16avos de final": "R32", "32avos de final": "R64",
          "64avos de final": "R128",
          # Los Masters con cuadro de 56 usan estos nombres:
          "Dieciseisavos de final": "R32", "Treintaidosavos de final": "R64", "Sesentaicuatroavos de final": "R128",
          "Ronda de 32": "R32", "Ronda de 64": "R64", "Ronda de 128": "R128"}

# Estadísticas que lee la página, agrupadas por su sección (el nombre «Total» sale en dos).
ESTADISTICAS = {
    "Servicio": ["Aces", "Dobles faltas", "Primer servicio", "Segundo servicio", "Puntos con 1er saque",
                 "Puntos con 2º saque", "Juegos de servicio jugados", "Puntos de quiebre recuperados"],
    "Puntos": ["Total", "Puntos ganados sacando", "Puntos ganados con la devolución", "Máxima racha de puntos"],
    "Juegos": ["Total", "Juegos de servicio ganados", "Juegos consecutivos máximos"],
    "Devolución": ["Puntos restando 1er saque", "Puntos restando 2º saque", "Juegos de devolución jugados",
                   "Puntos de quiebre convertidos"],
    "Varios": ["Desempates"],
}
NECESARIAS = ["Aces", "Dobles faltas", "Primer servicio", "Puntos con 1er saque", "Puntos con 2º saque",
              "Puntos de quiebre recuperados"]


class PartidoNoValido(Exception):
    """El partido no se guarda. `reintentar` indica si merece la pena volver a mirarlo más tarde."""

    def __init__(self, motivo, reintentar=False, cuenta_intento=True):
        super().__init__(motivo)
        self.motivo = motivo
        self.reintentar = reintentar
        self.cuenta_intento = cuenta_intento


# ------------------------------------------------------------------ 1. Lectura del texto
def id_evento(url):
    """El identificador del partido va al final de la dirección: ...#id:17428229"""
    m = re.search(r"#id:(\d+)", url)
    if m:
        return m.group(1)
    m = re.search(r"/([A-Za-z0-9]+)/?$", url.split("#")[0])
    return m.group(1) if m else None


def valor_siguiente(lineas, etiqueta):
    """Texto de la línea que sigue a la que vale `etiqueta` (None si no está)."""
    for i, linea in enumerate(lineas[:-1]):
        if linea == etiqueta:
            return lineas[i + 1]
    return None


def leer_estadisticas(lineas):
    """{(sección, nombre): (valor del jugador izquierdo, valor del derecho)}.

    En el texto cada estadística son tres líneas seguidas: valor izquierda, nombre, valor derecha.
    """
    try:
        inicio = lineas.index("TODOS")          # pestañas TODOS | 1.º | 2.º: nos quedamos con «TODOS»
    except ValueError:
        return {}
    encontradas, seccion = {}, None
    for i in range(inicio, len(lineas) - 1):
        linea = lineas[i]
        if linea == "Sobre el evento":
            break
        if linea in ESTADISTICAS:
            seccion = linea
        elif seccion and linea in ESTADISTICAS[seccion] and (seccion, linea) not in encontradas:
            encontradas[(seccion, linea)] = (lineas[i - 1], lineas[i + 1])
    return encontradas


def numeros(valor):
    """'47/61 (77%)' -> (47, 61) ; '6' -> (6, None) ; otra cosa -> (None, None)."""
    m = re.match(r"^(\d+)/(\d+)", valor or "")
    if m:
        return int(m.group(1)), int(m.group(2))
    return (int(valor), None) if (valor or "").isdigit() else (None, None)


def estadisticas_de(encontradas, lado):
    """Pasa las estadísticas de un jugador (lado 0 = izquierda, 1 = derecha) a nuestras columnas,
    más los datos extra que solo sirven para comprobar que todo cuadra."""
    def v(seccion, nombre):
        par = encontradas.get((seccion, nombre))
        return numeros(par[lado]) if par else (None, None)

    return {
        "aces": v("Servicio", "Aces")[0],
        "dobles_faltas": v("Servicio", "Dobles faltas")[0],
        "puntos_saque": v("Servicio", "Primer servicio")[1],
        "primeros_saques_dentro": v("Servicio", "Primer servicio")[0],
        "puntos_ganados_1er": v("Servicio", "Puntos con 1er saque")[0],
        "puntos_ganados_2o": v("Servicio", "Puntos con 2º saque")[0],
        "break_points_salvados": v("Servicio", "Puntos de quiebre recuperados")[0],
        "break_points_afrontados": v("Servicio", "Puntos de quiebre recuperados")[1],
        # --- solo para validar, no se guardan ---
        "puntos_ganados_sacando": v("Puntos", "Puntos ganados sacando")[0],
        "puntos_totales": v("Puntos", "Total")[0],
        "puntos_ganados_devolucion": v("Puntos", "Puntos ganados con la devolución")[0],
        "breaks_convertidos": v("Devolución", "Puntos de quiebre convertidos")[0],
    }


def set_normal(h, a):
    """¿Es un set que acaba sin tie-break? (6-0 a 6-4, o 7-5)"""
    return (max(h, a) == 6 and min(h, a) <= 4) or (max(h, a) == 7 and min(h, a) == 5)


def set_con_tiebreak(h, tb_h, a, tb_a):
    """¿Es un 7-6 / 6-7 con un tie-break válido? (7 puntos con 2 de ventaja, o más si hace falta)"""
    if {h, a} != {6, 7}:
        return False
    ganador, perdedor = (tb_h, tb_a) if h == 7 else (tb_a, tb_h)
    return ganador >= 7 and ganador - perdedor >= 2 and (ganador == 7 or ganador - perdedor == 2)


def interpretar_sets(nums, quedan, ganados_izq):
    """Todas las formas de repartir los números en `quedan` sets que dejan `ganados_izq` sets al jugador
    de la izquierda. Un set normal ocupa 2 números (juegos izquierda, juegos derecha); un set con
    tie-break ocupa 4 (juegos izquierda, puntos del tie-break izquierda, juegos derecha, puntos
    del tie-break derecha), como en «7 7 6 3» = 7-6 con tie-break 7-3."""
    if quedan == 0:
        return [[]] if not nums and ganados_izq == 0 else []
    soluciones = []
    if len(nums) >= 2 and set_normal(nums[0], nums[1]):
        gana = 1 if nums[0] > nums[1] else 0
        if ganados_izq - gana >= 0:
            for resto in interpretar_sets(nums[2:], quedan - 1, ganados_izq - gana):
                soluciones.append([(nums[0], nums[1], None)] + resto)
    if len(nums) >= 4 and set_con_tiebreak(*nums[:4]):
        gana = 1 if nums[0] > nums[2] else 0
        if ganados_izq - gana >= 0:
            for resto in interpretar_sets(nums[4:], quedan - 1, ganados_izq - gana):
                soluciones.append([(nums[0], nums[2], (nums[1], nums[3]))] + resto)
    return soluciones


def leer_marcador(lineas, inicio):
    """Lee los números que siguen a «FT - 1h 11m»: los juegos de cada set (con los puntos del
    tie-break si lo hubo) y, al final, un par con los sets ganados por cada jugador.
    Devuelve (sets, sets ganados); cada set es (juegos izquierda, juegos derecha, tie-break o None)."""
    nums = []
    for linea in lineas[inicio:]:
        if not linea.isdigit():
            break
        nums.append(int(linea))
    if len(nums) < 4:
        raise PartidoNoValido(f"marcador que no sé interpretar: {nums}")
    ganados = (nums[-2], nums[-1])
    posibles = interpretar_sets(nums[:-2], sum(ganados), ganados[0])
    if len(posibles) != 1:
        raise PartidoNoValido(f"marcador que no sé interpretar o ambiguo: {nums} ({len(posibles)} lecturas)")
    return posibles[0], ganados


def leer_clasificacion(lineas):
    """Ranking ATP y puntos de los dos jugadores, del bloque «Clasificaciones» de la página:
    «Clasificaciones / 49º / 1075 / ATP / 33º / 1445 / ...». Devuelve [(posición, puntos) izquierda,
    (posición, puntos) derecha], o None si el bloque no está o no tiene ese formato."""
    for i, linea in enumerate(lineas):
        if linea != "Clasificaciones":
            continue
        bloque = lineas[i + 1:i + 6]
        if (len(bloque) == 5 and bloque[2] == "ATP"
                and re.fullmatch(r"\d+º", bloque[0]) and re.fullmatch(r"\d+º", bloque[3])
                and bloque[1].replace(".", "").isdigit() and bloque[4].replace(".", "").isdigit()):
            return [(int(bloque[0][:-1]), int(bloque[1].replace(".", ""))),
                    (int(bloque[3][:-1]), int(bloque[4].replace(".", "")))]
    return None


# ------------------------------------------------------------------ 2. Del texto al partido
def parsear_partido(texto, url, jugadores):
    """Convierte el texto visible de la página de un partido al formato de nuestra base de datos."""
    lineas = [l.strip() for l in texto.splitlines() if l.strip()]
    evento = id_evento(url)
    if not evento:
        raise PartidoNoValido("no encuentro el identificador del partido en la dirección")

    # --- Competición: «Tenis, ATP 1000, Paris, France, Octavos de final» ---
    competicion = valor_siguiente(lineas, "Competición")
    if not competicion:
        raise PartidoNoValido("no encuentro la competición", reintentar=True)
    partes = [p.strip() for p in competicion.split(",")]
    if partes[0] != "Tenis" or len(partes) < 4:
        raise PartidoNoValido(f"competición con formato inesperado: {competicion}")
    categoria_txt, ronda_txt, torneo_nombre = partes[1], partes[-1], ", ".join(partes[2:-1])

    # Filtro 1: solo Masters 1000 y Grand Slams, y no la fase de clasificación.
    if "grand slam" in categoria_txt.lower():
        categoria = "Grand Slam"
    elif categoria_txt in CATEGORIAS:
        categoria = CATEGORIAS[categoria_txt]
    else:
        raise PartidoNoValido(f"no es Masters 1000 ni Grand Slam ({categoria_txt})")
    if re.search(r"clasificaci|qualif", ronda_txt, re.I):
        raise PartidoNoValido(f"es de la fase de clasificación ({ronda_txt})")

    # --- Jugadores: el título dice «...<ronda>Arthur Fils – Taylor Fritz marcador en directo...» ---
    titulo = next((l for l in lineas if l.startswith("Tenis") and " marcador en directo" in l), None)
    if not titulo or ronda_txt not in titulo:
        raise PartidoNoValido("no encuentro los nombres de los jugadores")
    nombres = titulo.split(ronda_txt, 1)[1].split(" marcador en directo")[0]
    nombres = [n.strip() for n in re.split(r"\s[–-]\s", nombres)]
    if len(nombres) != 2 or any("/" in n for n in nombres):
        raise PartidoNoValido(f"no son dos jugadores individuales: {nombres} (¿dobles?)")

    # --- Estado: solo nos interesan los terminados («FT - 1h 11m») ---
    fin = next((i for i, l in enumerate(lineas) if re.match(r"^FT - (?:\d+h )?\d+m$", l)), None)
    if fin is None:
        raise PartidoNoValido("el partido no ha terminado (o su estado no lo reconozco)",
                              reintentar=True, cuenta_intento=False)
    m = re.match(r"^FT - (?:(\d+)h )?(\d+)m$", lineas[fin])
    minutos = int(m.group(1) or 0) * 60 + int(m.group(2))
    sets, ganados = leer_marcador(lineas, fin + 1)
    izquierda_gana = ganados[0] > ganados[1]
    # Como en el archivo histórico: marcador desde el punto de vista del ganador, y entre paréntesis
    # los puntos que consiguió en el tie-break el que lo perdió, p. ej. «7-6(4) 6-3».
    def texto_set(izq, der, tb):
        g, p = (izq, der) if izquierda_gana else (der, izq)
        return f"{g}-{p}" + (f"({min(tb)})" if tb else "")
    resultado = " ".join(texto_set(*st) for st in sets)

    # --- Fecha: «5/11/202619:00» (día/mes/año) ---
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", valor_siguiente(lineas, "Fecha y hora") or "")
    if not m:
        raise PartidoNoValido("no encuentro la fecha del partido")
    fecha = date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()

    # --- Estadísticas y filtro 2: que existan y que cuadren entre sí ---
    encontradas = leer_estadisticas(lineas)
    faltan = [n for n in NECESARIAS if ("Servicio", n) not in encontradas]
    if faltan:
        raise PartidoNoValido(f"todavía no hay estadísticas ({', '.join(faltan)})", reintentar=True)
    est = [estadisticas_de(encontradas, 0), estadisticas_de(encontradas, 1)]
    if any(v is None for e in est for k, v in e.items() if k in
           ("aces", "dobles_faltas", "puntos_saque", "primeros_saques_dentro", "puntos_ganados_1er",
            "puntos_ganados_2o", "break_points_salvados", "break_points_afrontados")):
        raise PartidoNoValido("alguna estadística no tiene el formato esperado", reintentar=True)
    problemas = filtrado.validar_estadisticas(est[0], est[1])
    if problemas:
        raise PartidoNoValido("estadísticas incoherentes: " + "; ".join(problemas), reintentar=True)

    # --- Homogeneización: torneo, jugadores y partido en el formato de nuestra base de datos ---
    superficie = SUPERFICIES.get(valor_siguiente(lineas, "Tipo de suelo"), valor_siguiente(lineas, "Tipo de suelo"))
    torneo_id = f"SS-{fecha[:4]}-{filtrado.normalizar_nombre(torneo_nombre).replace(' ', '-')}"
    ids = [jugadores.obtener(n)[0] for n in nombres]
    ganador, perdedor = (ids[0], ids[1]) if izquierda_gana else (ids[1], ids[0])
    partido_id = f"SS-{evento}"
    columnas = ["aces", "dobles_faltas", "puntos_saque", "primeros_saques_dentro", "puntos_ganados_1er",
                "puntos_ganados_2o", "break_points_salvados", "break_points_afrontados"]
    clasificacion = leer_clasificacion(lineas) or []
    return {
        # Ranking de cada jugador en el momento del partido (se guarda con la fecha de inicio del torneo)
        "ranking": [{"jugador_id": ids[i], "posicion": pos, "puntos": pts}
                    for i, (pos, pts) in enumerate(clasificacion)],
        "torneo": {"id": torneo_id, "nombre": torneo_nombre, "categoria": categoria,
                   "superficie": superficie, "fecha_inicio": fecha},
        "jugadores": [{"id": ids[0], "nombre": nombres[0]}, {"id": ids[1], "nombre": nombres[1]}],
        "partido": {"id": partido_id, "torneo_id": torneo_id, "ronda": RONDAS.get(ronda_txt, ronda_txt),
                    "ganador_id": ganador, "perdedor_id": perdedor, "resultado": resultado, "minutos": minutos},
        "estadisticas": [{"partido_id": partido_id, "jugador_id": ids[i], **{c: est[i][c] for c in columnas}}
                         for i in (0, 1)],
    }


def eventos_del_cuadro(html):
    """Direcciones de los partidos que aparecen en el cuadro del torneo (HTML de la página).

    Cada partido del cuadro es un enlace del tipo <a href="/es/event/17428203"> con los nombres
    de los dos jugadores y, si se ha jugado, los sets de cada uno. Los que no tienen ningún
    número (todavía no han empezado) se saltan para no abrir páginas inútiles.
    """
    corte = re.search(r"Qualifying</bdi>", html)   # tras este título empieza el cuadro de la clasificación
    if corte:
        html = html[:corte.start()]
    urls = []
    for m in re.finditer(r'<a href="(/(?:[a-z-]+/)?event/\d+)">(.*?)</a>', html, re.S):
        marcadores = re.findall(r"white-space: nowrap;\">\s*(\d+)\s*</span>", m.group(2))
        if not marcadores:
            continue
        url = "https://www.sofascore.com" + m.group(1)
        if url not in urls:
            urls.append(url)
    return urls


# Pulsa «ronda anterior» del cuadro principal (no el de la clasificación). Devuelve 1 si pudo pulsar.
JS_RONDA_ANTERIOR = """
const botones = [...document.querySelectorAll('button[aria-label="Previous round"]')].filter(b => !b.disabled);
const titulo = [...document.querySelectorAll('bdi')].find(e => /Qualifying$/.test(e.textContent.trim()));
const principales = titulo ? botones.filter(b => b.compareDocumentPosition(titulo) & Node.DOCUMENT_POSITION_FOLLOWING) : botones;
const b = principales[principales.length - 1];
if (!b) return 0;
b.scrollIntoView({block: 'center'});
b.click();
return 1;
"""


# ------------------------------------------------------------------ 3. La parte que abre la web
class FuenteSofascore:
    """Abre cada partido en Chrome (Selenium) y lo convierte con parsear_partido.

    `urls`: direcciones de partidos a vigilar. `semilla`: la dirección de un partido del torneo;
    de su pestaña «Cuadro» se sacan los enlaces a los demás partidos (sin probar todavía).
    """
    MAX_INTENTOS = 6          # veces que se vuelve a mirar un partido con estadísticas incompletas

    def __init__(self, urls=(), semilla=None, pausa=4, evento=None):
        self.urls = list(urls)
        self.semilla = semilla
        self.evento = evento          # torneo del calendario (calendario.py): permite buscar la semilla solo
        self.pausa = pausa            # segundos entre página y página: consultas poco frecuentes
        self.jugadores = filtrado.Jugadores()
        self.descartados = set()      # partidos que no merece la pena volver a mirar
        self.intentos = {}
        self.sin_ranking = set()      # partidos cuya página no trae el ranking de los jugadores

    # -- navegador --
    def _abrir(self):
        from selenium import webdriver
        opciones = webdriver.ChromeOptions()
        opciones.page_load_strategy = "eager"      # no espera a los anuncios
        # Para gastar poco: sin ventana, sin imágenes y sin sonido. Con TENIS_VER_CHROME=1 se ve el
        # navegador (útil si algo falla y quieres mirar qué está pasando).
        if os.environ.get("TENIS_VER_CHROME") != "1":
            opciones.add_argument("--headless=new")
        for argumento in ("--disable-gpu", "--mute-audio", "--disable-extensions", "--window-size=1366,1600"):
            opciones.add_argument(argumento)
        opciones.add_experimental_option("prefs", {"profile.managed_default_content_settings.images": 2})
        driver = webdriver.Chrome(options=opciones)
        driver.set_page_load_timeout(40)
        return driver

    @staticmethod
    def _cargar(driver, url):
        from selenium.webdriver.common.by import By
        try:
            driver.get(url)
        except Exception as error:
            print(f"    la carga tardó demasiado; sigo con lo que haya ({type(error).__name__})")
        # Las estadísticas se pintan con JavaScript y tardan en salir (y a veces hasta que se baja
        # la página), así que en vez de esperar un tiempo fijo se mira el texto cada 2 segundos.
        inicio = time.time()
        cookies_cerradas = False
        texto = ""
        while time.time() - inicio < 40:
            if not cookies_cerradas:
                for boton in ("Consentir", "Aceptar", "Accept", "Agree"):
                    botones = driver.find_elements(By.XPATH, f"//button[contains(., '{boton}')]")
                    if botones:
                        try:
                            botones[0].click()
                            cookies_cerradas = True
                            time.sleep(2)
                            break
                        except Exception:
                            pass
            try:
                texto = driver.find_element(By.TAG_NAME, "body").text
            except Exception:
                texto = ""
            if "Primer servicio" in texto:
                break                      # ya están las estadísticas
            if time.time() - inicio > 15 and "FT - " not in texto:
                break                      # no ha terminado: no merece la pena esperar más
            driver.execute_script("window.scrollBy(0, 700)")   # algunas partes solo se pintan al bajar
            time.sleep(2)
        return texto

    @staticmethod
    def _diagnostico(nombre, texto):
        """Guarda lo que veía el navegador, para poder saber por qué una página no salió como se esperaba."""
        carpeta = db.DB_PATH.parent
        archivo = carpeta / f"diagnostico_{nombre}.txt"
        try:
            archivo.write_text(texto or "(página vacía)", encoding="utf-8")
            primera = " | ".join((texto or "").split("\n")[:6])[:200]
            print(f"    (diagnóstico guardado en {archivo}) Primeras líneas: {primera}")
        except OSError as error:
            print(f"    no pude guardar el diagnóstico: {error}")

    def _descubrir(self, driver, semilla):
        """Direcciones de los partidos del torneo, sacadas de la pestaña «Cuadro» de la página semilla."""
        from selenium.webdriver.common.by import By
        texto = self._cargar(driver, semilla)
        pestanas = driver.find_elements(By.CSS_SELECTOR, "[data-testid='tab-knockout']")
        if not pestanas:
            print("    no encuentro la pestaña «Cuadro» en la página semilla")
            self._diagnostico("semilla", texto)
        if pestanas:   # con JavaScript, porque un anuncio puede tapar el botón
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'}); arguments[0].click();", pestanas[0])
            time.sleep(4)
        urls = eventos_del_cuadro(driver.page_source)
        # El cuadro solo muestra unas pocas rondas a la vez: se retrocede ronda a ronda
        for _ in range(8):
            if not driver.execute_script(JS_RONDA_ANTERIOR):
                break   # ya estamos en la primera ronda
            time.sleep(2)
            nuevas = [u for u in eventos_del_cuadro(driver.page_source) if u not in urls]
            print(f"    cuadro: {len(nuevas)} partido(s) más al retroceder una ronda")
            urls += nuevas
        url_semilla = f"https://www.sofascore.com/es/event/{id_evento(semilla)}"
        return urls if url_semilla in urls else [semilla] + urls

    # -- búsqueda automática de un partido del torneo (para no pasar la dirección a mano) --
    PORTADA = "https://www.sofascore.com/es/tennis"

    def _archivo_semillas(self):
        return db.DB_PATH.parent / "semillas.json"

    def _semilla_guardada(self):
        """Semilla encontrada en una ejecución anterior para este torneo (así no se busca cada vez)."""
        try:
            return json.loads(self._archivo_semillas().read_text(encoding="utf-8")).get(self._clave_evento())
        except (OSError, ValueError):
            return None

    def _clave_evento(self):
        return f"{self.evento['inicio']} {self.evento['nombre']}"

    def _guardar_semilla(self, url):
        try:
            try:
                datos = json.loads(self._archivo_semillas().read_text(encoding="utf-8"))
            except (OSError, ValueError):
                datos = {}
            datos[self._clave_evento()] = url
            self._archivo_semillas().write_text(json.dumps(datos, indent=2), encoding="utf-8")
        except OSError as error:
            print(f"    no pude guardar la semilla: {error}")

    def _participantes(self):
        """Nombres de los jugadores dados de alta para este torneo (tabla participante)."""
        filas = db.consultar(
            "SELECT DISTINCT j.nombre FROM participante p JOIN jugador j ON j.id = p.jugador_id "
            "JOIN torneo t ON t.id = p.torneo_id WHERE t.categoria = ? "
            "AND ABS(julianday(t.fecha_inicio) - julianday(?)) <= 7",
            (self.evento["categoria"], self.evento["inicio"]))
        return [f["nombre"] for f in filas]

    def _semilla_automatica(self, driver):
        """Busca en la portada de tenis de Sofascore un partido del torneo en curso.

        Cómo: de la portada se sacan los enlaces a partidos; el enlace lleva los apellidos de los dos
        jugadores («alcaraz-sinner»). Nos quedamos con los que tienen a dos de los jugadores dados de
        alta para este torneo, abrimos alguno y comprobamos en su página que es ATP 1000 o Grand Slam y
        no de clasificación. Lo encontrado se guarda en data/semillas.json."""
        guardada = self._semilla_guardada()
        if guardada:
            return guardada
        if calendario.hoy() < date.fromisoformat(self.evento["inicio"]):
            return None   # aún no hay partidos de cuadro principal: nada que buscar
        nombres = self._participantes()
        if len(nombres) < 2:
            print("    el torneo no tiene participantes dados de alta; no puedo reconocer sus partidos")
            return None
        fichas = []
        for nombre in nombres:
            tokens = {t for t in filtrado.normalizar_nombre(nombre).split() if len(t) >= 4}
            if tokens:
                fichas.append(tokens)

        texto = self._cargar(driver, self.PORTADA)
        html = driver.page_source
        candidatos = []
        for m in re.finditer(r'href="(/(?:[a-z]{2}/)?tennis/match/[^"]*#id:\d+)"', html):
            enlace = m.group(1)
            palabras = set(re.split(r"[-/]", enlace.split("#")[0].lower()))
            jugadores = sum(1 for tokens in fichas if tokens & palabras)
            url = "https://www.sofascore.com" + enlace
            if jugadores >= 2 and url not in candidatos:
                candidatos.append(url)
        if not candidatos:
            print("    en la portada no hay partidos con dos jugadores de este torneo")
            self._diagnostico("portada", texto)
            return None
        for url in candidatos[:4]:
            pagina = self._cargar(driver, url)
            if self._es_del_torneo(pagina):
                print(f"    semilla encontrada: {url}")
                # Si hay dos torneos en juego a la vez (un día entre Toronto y Cincinnati) el partido podría
                # ser del otro: en ese caso se usa hoy, pero no se guarda para siempre.
                if len(calendario.eventos_activos()) == 1:
                    self._guardar_semilla(url)
                return url
            time.sleep(self.pausa)
        print(f"    probé {min(len(candidatos), 4)} partido(s) de la portada y ninguno es del torneo")
        return None

    def _es_del_torneo(self, texto):
        """¿La página es de un partido de cuadro principal ATP 1000 / Grand Slam de la categoría del torneo?"""
        lineas = [l.strip() for l in texto.splitlines() if l.strip()]
        competicion = valor_siguiente(lineas, "Competición")
        if not competicion:
            return False
        partes = [p.strip() for p in competicion.split(",")]
        if partes[0] != "Tenis" or len(partes) < 4:
            return False
        categoria_txt, ronda_txt = partes[1], partes[-1]
        if re.search(r"clasificaci|qualif", ronda_txt, re.I):
            return False
        if "grand slam" in categoria_txt.lower():
            return self.evento["categoria"] == "Grand Slam"
        return CATEGORIAS.get(categoria_txt) == self.evento["categoria"]

    # -- contrato con actualizar.py --
    def _cargar_seguro(self, url):
        """Carga la página; si el navegador se atasca (Chrome a veces deja de responder con tanto anuncio)
        o la página no llega a pintarse, se reinicia Chrome y se reintenta UNA vez."""
        for intento in (1, 2):
            try:
                texto = self._cargar(self._driver, url)
                if "Competición" in texto:
                    return texto
                motivo = "la página no llegó a pintarse"
            except Exception as error:
                motivo = f"{type(error).__name__}: {str(error).splitlines()[0] if str(error) else ''}"
            if intento == 1:
                print(f"    {motivo}; reinicio Chrome y reintento")
                try:
                    self._driver.quit()
                except Exception:
                    pass
                self._driver = self._abrir()
        raise RuntimeError("la página no cargó ni al reintentar (se volverá a probar en la próxima ejecución)")

    def partidos_terminados(self):
        resultados = []
        self._driver = self._abrir()
        try:
            urls = list(self.urls)
            semilla = self.semilla
            if not semilla and not urls and self.evento:
                semilla = self._semilla_automatica(self._driver)
                if not semilla:
                    print("    todavía no encuentro ningún partido del torneo en Sofascore; "
                          "lo intento de nuevo en la próxima consulta")
                    return []
            if semilla:
                urls += [u for u in self._descubrir(self._driver, semilla) if u not in urls]
            print(f"    {len(urls)} partido(s) que mirar")
            for url in urls:
                evento = id_evento(url)
                if evento in self.descartados:
                    continue
                if self._completo(evento):
                    continue   # ya lo tenemos (con su ranking): no hace falta volver a abrir la página
                texto = None
                try:
                    texto = self._cargar_seguro(url)
                    datos = parsear_partido(texto, url, self.jugadores)
                except PartidoNoValido as error:
                    print(f"    {evento}: descartado: {error.motivo}")
                    if error.reintentar and error.cuenta_intento and texto is not None:
                        self._diagnostico(evento, texto)
                    if error.cuenta_intento:
                        self.intentos[evento] = self.intentos.get(evento, 0) + 1
                    if not error.reintentar or self.intentos.get(evento, 0) >= self.MAX_INTENTOS:
                        self.descartados.add(evento)
                except Exception as error:
                    print(f"    {evento}: no se pudo leer: {str(error).splitlines()[0] if str(error) else type(error).__name__}")
                else:
                    if len(datos["ranking"]) < 2:
                        self.sin_ranking.add(evento)   # la página no trae su ranking: no insistir
                    self._fecha_inicio_del_torneo(datos["torneo"])
                    resultados.append(datos)
                time.sleep(self.pausa)
        finally:
            try:
                self._driver.quit()
            except Exception:
                pass
        return resultados

    def _completo(self, evento):
        """¿Está el partido guardado y con el ranking de sus dos jugadores? (Los guardados antes de que
        existiera el ranking se vuelven a abrir una vez para completarlos.)"""
        if evento in self.sin_ranking:
            return db.consultar("SELECT 1 FROM partido WHERE id = ?", (f"SS-{evento}",)) != []
        filas = db.consultar(
            "SELECT COUNT(DISTINCT r.jugador_id) n FROM partido p "
            "JOIN torneo t ON t.id = p.torneo_id "
            "JOIN ranking r ON r.fecha = t.fecha_inicio AND r.jugador_id IN (p.ganador_id, p.perdedor_id) "
            "WHERE p.id = ?", (f"SS-{evento}",))
        if filas[0]["n"] == 2:
            return True
        # Si no está guardado hay que abrirlo; si lo está pero sin ranking, también (una vez por ejecución).
        return False

    def _fecha_inicio_del_torneo(self, torneo):
        """La fecha de inicio del torneo es la del primer partido que hayamos visto."""
        previa = db.consultar("SELECT fecha_inicio FROM torneo WHERE id = ?", (torneo["id"],))
        if previa and previa[0]["fecha_inicio"]:
            torneo["fecha_inicio"] = min(torneo["fecha_inicio"], previa[0]["fecha_inicio"])


# ------------------------------------------------------------------ prueba sin internet
if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit('Uso: python fuente_sofascore.py ejemplos/partido_texto.txt "https://...#id:17428229"')
    with open(sys.argv[1], encoding="utf-8") as f:
        texto = f.read()
    try:
        datos = parsear_partido(texto, sys.argv[2], filtrado.Jugadores())
    except PartidoNoValido as error:
        sys.exit(f"Partido descartado: {error.motivo}")
    print(json.dumps(datos, indent=2, ensure_ascii=False))
