"""
Genera la planilla de asistencia de SALIDA del día en el portal de
Empleados Públicos de La Rioja y descarga el PDF.

Variables de entorno:
  PORTAL_CUIL, PORTAL_PASSWORD   (obligatorias, van como Secrets)
  ORGANISMO   (default: UNIDAD DE CONTROL INTERNO - VIALIDAD)
  TURNO       (default: Turno Mañana)
  TIPO        (default: Salida)
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID   (opcionales: aviso + PDF al celular)
  BASE_URL    (opcional, para pruebas)
  SKIP_HOUR_CHECK=1  (opcional, para pruebas fuera de horario)
"""
import os
import re
import sys
import json
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

BASE_URL = os.environ.get("BASE_URL", "https://empleadospublicos.larioja.gob.ar").rstrip("/")
ASISTENCIA_URL = f"{BASE_URL}/asistencia/"
ORGANISMO = os.environ.get("ORGANISMO", "UNIDAD DE CONTROL INTERNO - VIALIDAD")
TURNO = os.environ.get("TURNO", "Turno Mañana")
TIPO = os.environ.get("TIPO", "Salida")
CUIL = os.environ.get("PORTAL_CUIL", "")
PASSWORD = os.environ.get("PORTAL_PASSWORD", "")
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "")
OUT_DIR = Path(os.environ.get("OUT_DIR", "salida"))

TZ = ZoneInfo("America/Argentina/La_Rioja")
HOY = datetime.now(TZ)


def log(msg):
    print(f"[{datetime.now(TZ):%H:%M:%S}] {msg}", flush=True)


# ---------- Telegram (opcional) ----------
def _tg(method, fields, file_field=None, file_path=None):
    if not (TG_TOKEN and TG_CHAT):
        return
    url = f"https://api.telegram.org/bot{TG_TOKEN}/{method}"
    try:
        if file_path:
            boundary = uuid.uuid4().hex
            body = b""
            for k, v in fields.items():
                body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode()
            body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; "
                     f"filename=\"{Path(file_path).name}\"\r\nContent-Type: application/pdf\r\n\r\n").encode()
            body += Path(file_path).read_bytes() + f"\r\n--{boundary}--\r\n".encode()
            req = urllib.request.Request(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        else:
            req = urllib.request.Request(url, data=json.dumps(fields).encode(), headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30).read()
    except Exception as e:  # el aviso nunca debe romper la tarea
        log(f"No se pudo avisar por Telegram: {e}")


def avisar(texto, pdf=None):
    log(texto)
    if pdf:
        _tg("sendDocument", {"chat_id": TG_CHAT, "caption": texto}, "document", pdf)
    else:
        _tg("sendMessage", {"chat_id": TG_CHAT, "text": texto})


# ---------- Portal ----------
def hay_login(page):
    return page.locator("input[type=password]").count() > 0


def login(page):
    if not (CUIL and PASSWORD):
        raise RuntimeError("Faltan los secrets PORTAL_CUIL / PORTAL_PASSWORD.")
    log("Iniciando sesión…")
    pwd = page.locator("input[type=password]").first
    # El campo de usuario es el primer input de texto visible del mismo formulario
    form = pwd.locator("xpath=ancestor::form[1]")
    user = form.locator("input:not([type=hidden]):not([type=password]):not([type=checkbox])"
                        ":not([type=submit]):not([type=button])").first
    user.fill(CUIL)
    pwd.fill(PASSWORD)
    with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
        btn = form.locator("button[type=submit], input[type=submit], button:not([type])").first
        if btn.count():
            btn.click()
        else:
            pwd.press("Enter")
    page.goto(ASISTENCIA_URL, wait_until="domcontentloaded")
    if hay_login(page):
        raise RuntimeError("El login falló (¿CUIL o contraseña incorrectos, o el portal pide captcha?).")
    log("Sesión iniciada.")


LISTADO_URL = f"{BASE_URL}/asistencia/listado"

PARSEAR_LISTADO_JS = """(html) => {
    const d = new DOMParser().parseFromString(html, 'text/html');
    return [...d.querySelectorAll('table.table-hover tbody tr')].map(tr => {
        const td = [...tr.querySelectorAll('td')].map(c => c.textContent.replace(/\\s+/g, ' ').trim());
        const a = tr.querySelector('a[href*="/asistencia/imprimir/"]');
        return {hora: td[0], organismo: td[2], turno: td[3], tipo: td[4], personas: td[5],
                href: a ? a.getAttribute('href') : null};
    }).filter(f => f.hora && f.href);
}"""


def planillas_del_dia(page):
    """Lee 'Mis planillas del día'.

    El portal no trae esa tabla en la página: la carga después por AJAX desde
    /asistencia/listado. Se pide ese listado directamente. Si no se puede leer
    con certeza, se lanza un error y NO se genera nada (para no duplicar).
    """
    r = page.request.get(LISTADO_URL, headers={"X-Requested-With": "XMLHttpRequest"})
    html = r.text()
    if r.status != 200:
        raise RuntimeError(f"No pude leer 'Mis planillas del día' (el portal respondió {r.status}). No generé nada.")
    if "<html" in html.lower()[:500] or 'type="password"' in html:
        raise RuntimeError("El listado de planillas devolvió una página inesperada (¿se cerró la sesión?). No generé nada.")
    filas = page.evaluate(PARSEAR_LISTADO_JS, html)
    log(f"Planillas del día: {len(filas)} ({', '.join(f['hora'] + ' ' + f['tipo'] for f in filas) or 'ninguna'})")
    return filas


def buscar_existente(page):
    for f in planillas_del_dia(page):
        if (f["organismo"].upper() == ORGANISMO.upper()
                and f["turno"].upper() == TURNO.upper()
                and f["tipo"].upper() == TIPO.upper()):
            return f
    return None


def descargar_pdf(page, href):
    url = href if href.startswith("http") else BASE_URL + href
    r = page.request.get(url)
    if r.status != 200 or not r.body().startswith(b"%PDF"):
        raise RuntimeError(f"No pude bajar el PDF ({r.status}).")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    nombre = f"Planilla_{TIPO}_{HOY:%Y-%m-%d}_{re.sub(r'[^A-Za-z0-9]+', '_', ORGANISMO).strip('_')}.pdf"
    destino = OUT_DIR / nombre
    destino.write_bytes(r.body())
    log(f"PDF guardado en {destino}")
    return destino


def main():
    if HOY.weekday() >= 5:
        log("Es fin de semana: no hago nada.")
        return 0
    if not os.environ.get("SKIP_HOUR_CHECK") and HOY.hour >= 14:
        avisar(f"⚠️ Son las {HOY:%H:%M}: ya pasaron las 14 hs y el portal no deja generar la planilla. Hacela a mano si todavía se puede.")
        return 1

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(locale="es-AR").new_page()
        page.set_default_timeout(30000)
        try:
            page.goto(ASISTENCIA_URL, wait_until="domcontentloaded")
            if hay_login(page):
                login(page)

            existente = buscar_existente(page)
            if existente:
                log(f"Ya existe una planilla de {TIPO} de hoy ({existente['hora']}): no genero otra.")
                pdf = descargar_pdf(page, existente["href"])
                avisar(f"✅ La planilla de {TIPO.lower()} del {HOY:%d/%m} ya estaba generada "
                       f"({existente['personas']} personas). Te mando el PDF.", pdf)
                return 0

            log("Completando el formulario…")
            page.select_option("#empleadosbundle_asistencia_organismo", label=ORGANISMO)
            page.select_option("#empleadosbundle_asistencia_turno", label=TURNO)
            page.select_option("#empleadosbundle_asistencia_isEntrada", label=TIPO)

            # Verificación antes de enviar
            sel = page.evaluate("""() => ['organismo','turno','isEntrada'].map(k => {
                const s = document.getElementById('empleadosbundle_asistencia_' + k);
                return s.options[s.selectedIndex].text.trim(); })""")
            if [x.upper() for x in sel] != [ORGANISMO.upper(), TURNO.upper(), TIPO.upper()]:
                raise RuntimeError(f"El formulario no quedó como esperaba: {sel}")

            log("Generando planilla (un solo clic)…")
            try:
                with page.expect_response(lambda r: "/asistencia/imprimir/" in r.url, timeout=60000):
                    page.click("#empleadosbundle_asistencia_submit")
            except PWTimeout:
                log("No vi la respuesta del PDF; verifico en la tabla…")

            # Verificación: volver a la tabla y buscar la fila (nunca se reintenta el clic)
            page.goto(ASISTENCIA_URL, wait_until="domcontentloaded")
            nueva = buscar_existente(page)
            if not nueva:
                raise RuntimeError("Hice clic en 'Generar Planilla' pero no aparece en la tabla. "
                                   "Revisá el portal (hay tiempo hasta las 14 hs). No reintenté para no duplicar.")
            pdf = descargar_pdf(page, nueva["href"])
            avisar(f"✅ Planilla de {TIPO.lower()} del {HOY:%d/%m} generada ({nueva['personas']} personas). Te mando el PDF.", pdf)
            return 0
        except Exception as e:
            try:
                OUT_DIR.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(OUT_DIR / "error.png"), full_page=True)
            except Exception:
                pass
            avisar(f"❌ Falló la planilla de {TIPO.lower()} del {HOY:%d/%m}: {e}  (Tenés hasta las 14 hs para hacerla a mano.)")
            return 1
        finally:
            browser.close()


if __name__ == "__main__":
    sys.exit(main())
