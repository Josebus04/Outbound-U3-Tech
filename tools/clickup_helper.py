#!/usr/bin/env python3
"""Capa compartida de acceso a ClickUp para la máquina de prospección de U3 TECH.

Toda la lógica de ClickUp vive acá y no se reimplementa en ningún otro archivo
(regla R2 de CLAUDE.md). Los IDs de listas y campos salen de tools/config.json,
que es el reflejo de la infraestructura existente descrita en la sección 1 del
workflow. Este módulo nunca crea campos, estatus, listas ni carpetas.

Referencia: workflows/outbound_u3tech_v2.md, secciones 1, 2 y 10.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import requests

# --------------------------------------------------------------------------
# Rutas y configuración
# --------------------------------------------------------------------------

RAIZ = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(__file__).resolve().parent / "config.json"

with CONFIG_PATH.open(encoding="utf-8") as fh:
    CONFIG: dict[str, Any] = json.load(fh)

CAMPOS: dict[str, Any] = CONFIG["custom_fields"]
WORKSPACE_ID: str = CONFIG["workspace_id"]

# Prioridad: la API de ClickUp usa enteros. Sección 2.2 del workflow.
PRIORIDADES: dict[str, int | None] = CONFIG["priority_map"]
PRIORIDAD_POR_ENTERO: dict[int, str] = {
    v: k for k, v in PRIORIDADES.items() if isinstance(v, int)
}

API = "https://api.clickup.com/api/v2"
MAX_INTENTOS = 3          # sección 10: máximo 3 intentos ante 429
ESPERA_BASE = 10          # sección 10: espera de 10s, con backoff
TIMEOUT = 30

log = logging.getLogger("clickup")


class ClickUpError(RuntimeError):
    """Falla de ClickUp o de configuración local."""


# --------------------------------------------------------------------------
# .env
# --------------------------------------------------------------------------

def cargar_env(ruta: Path | None = None) -> None:
    """Carga el .env de la raíz del repo. Lo ya presente en el entorno gana.

    Usa python-dotenv si está instalado; si no, parsea el archivo a mano para
    no depender de que el venv esté armado.
    """
    ruta = ruta or (RAIZ / ".env")
    try:
        from dotenv import load_dotenv
        load_dotenv(ruta, override=False)
        return
    except ImportError:
        pass
    if not ruta.exists():
        return
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, _, valor = linea.partition("=")
        clave = clave.strip()
        valor = valor.strip().strip("'\"")
        if clave and clave not in os.environ:
            os.environ[clave] = valor


cargar_env()


def _api_key() -> str:
    key = os.environ.get("CLICKUP_API_KEY", "").strip()
    if not key:
        raise ClickUpError(
            "Falta CLICKUP_API_KEY. Cargala en el .env de la raíz del repo o en "
            "las variables de entorno del environment."
        )
    return key


# --------------------------------------------------------------------------
# Guarda de workspace
# --------------------------------------------------------------------------

def listas_conocidas() -> dict[str, str]:
    """Mapa list_id -> etiqueta legible, de las 6 listas de la sección 1."""
    salida: dict[str, str] = {}
    for icp, bloque in CONFIG["icp"].items():
        for nombre, list_id in bloque["lists"].items():
            salida[str(list_id)] = f"ICP {icp.upper()} · {nombre.upper()}"
    return salida


def _assert_lista_escribible(list_id: str) -> None:
    """Impide escribir fuera de las 6 listas del workflow.

    El token personal de ClickUp hereda todos los permisos del usuario y alcanza
    otros workspaces. Un ID equivocado escribiría ahí sin avisar. Este chequeo es
    puramente local, no cuesta una llamada, y corta esa posibilidad de raíz.
    """
    conocidas = listas_conocidas()
    if str(list_id) not in conocidas:
        raise ClickUpError(
            f"Lista {list_id} no pertenece a las 6 listas de config.json. "
            f"Escritura abortada. Conocidas: {', '.join(sorted(conocidas))}"
        )


def lists_for_icp(icp: str) -> dict[str, str]:
    """Devuelve las 3 listas de un ICP. Acepta 'a'/'A'/'b'/'B'."""
    clave = str(icp).strip().lower()
    if clave not in CONFIG["icp"]:
        raise ClickUpError(f"ICP desconocido: {icp!r}. Esperado 'a' o 'b'.")
    return dict(CONFIG["icp"][clave]["lists"])


# --------------------------------------------------------------------------
# Capa HTTP con reintento
# --------------------------------------------------------------------------

def _request(metodo: str, ruta: str, **kwargs: Any) -> Any:
    url = f"{API}{ruta}"
    cabeceras = {"Authorization": _api_key(), "Content-Type": "application/json"}
    cabeceras.update(kwargs.pop("headers", {}))

    ultimo = ""
    for intento in range(1, MAX_INTENTOS + 1):
        try:
            resp = requests.request(
                metodo, url, headers=cabeceras, timeout=TIMEOUT, **kwargs
            )
        except requests.RequestException as exc:
            ultimo = f"error de red: {exc}"
            if intento == MAX_INTENTOS:
                break
            espera = ESPERA_BASE * (2 ** (intento - 1))
            log.warning("%s %s -> %s, reintento %d/%d en %ds",
                        metodo, ruta, ultimo, intento, MAX_INTENTOS, espera)
            time.sleep(espera)
            continue

        if resp.status_code == 429 or resp.status_code >= 500:
            ultimo = f"HTTP {resp.status_code}"
            if intento == MAX_INTENTOS:
                break
            espera = int(resp.headers.get("Retry-After") or
                         ESPERA_BASE * (2 ** (intento - 1)))
            log.warning("%s %s -> %s, reintento %d/%d en %ds",
                        metodo, ruta, ultimo, intento, MAX_INTENTOS, espera)
            time.sleep(espera)
            continue

        if not resp.ok:
            raise ClickUpError(f"{metodo} {ruta} -> HTTP {resp.status_code}: "
                               f"{resp.text[:400]}")
        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            return resp.text

    raise ClickUpError(f"{metodo} {ruta} falló tras {MAX_INTENTOS} intentos "
                       f"({ultimo})")


# --------------------------------------------------------------------------
# Fechas y prioridades
# --------------------------------------------------------------------------

def to_ms(valor: Any) -> int | None:
    """Normaliza a timestamp en milisegundos. ClickUp no acepta otra cosa."""
    if valor is None:
        return None
    if isinstance(valor, bool):
        raise ClickUpError(f"Fecha inválida: {valor!r}")
    if isinstance(valor, (int, float)):
        n = int(valor)
        return n if n > 10**12 else n * 1000      # segundos -> milisegundos
    if isinstance(valor, datetime):
        dt = valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    if isinstance(valor, date):
        return int(datetime(valor.year, valor.month, valor.day,
                            tzinfo=timezone.utc).timestamp() * 1000)
    if isinstance(valor, str):
        return to_ms(datetime.fromisoformat(valor.strip()))
    raise ClickUpError(f"No sé convertir a milisegundos: {valor!r}")


def _prioridad_a_entero(valor: Any) -> int | None:
    """'urgent' -> 1. Acepta el entero directo o None."""
    if valor is None:
        return None
    if isinstance(valor, int) and not isinstance(valor, bool):
        if valor not in PRIORIDAD_POR_ENTERO:
            raise ClickUpError(f"Prioridad inválida: {valor}. Válidas: 1 a 4.")
        return valor
    clave = str(valor).strip().lower()
    if clave in ("", "none", "ninguna", "vacia", "vacía"):
        return None
    if clave not in PRIORIDADES:
        raise ClickUpError(f"Prioridad desconocida: {valor!r}. "
                           f"Válidas: {', '.join(PRIORIDADES)}")
    return PRIORIDADES[clave]


def prioridad_de(task: dict) -> str | None:
    """Lee la prioridad de una tarea como nombre. None = sin prioridad."""
    p = task.get("priority")
    if not p:
        return None
    if isinstance(p, dict):
        if p.get("priority"):
            return str(p["priority"]).lower()
        try:
            return PRIORIDAD_POR_ENTERO.get(int(p.get("id")))
        except (TypeError, ValueError):
            return None
    return PRIORIDAD_POR_ENTERO.get(int(p)) if str(p).isdigit() else None


# --------------------------------------------------------------------------
# Campos personalizados
# --------------------------------------------------------------------------

def _cfg_campo(nombre: str) -> dict[str, Any]:
    if nombre in CAMPOS:
        return CAMPOS[nombre]
    # tolerante a que falte el sufijo " :" o sobre espacio
    objetivo = nombre.strip().rstrip(":").strip().casefold()
    for clave, cfg in CAMPOS.items():
        if clave.strip().rstrip(":").strip().casefold() == objetivo:
            return cfg
    raise ClickUpError(
        f"Campo {nombre!r} no está en config.json. No se crean campos nuevos "
        f"(regla R4). Campos disponibles: {', '.join(sorted(CAMPOS))}"
    )


def _codificar_dropdown(nombre: str, cfg: dict, valor: Any) -> str | None:
    """Nombre de opción -> UUID.

    ClickUp escribe dropdowns por UUID de opción. Con el nombre falla en
    silencio y el campo queda vacío (sección 10). Además, dos opciones traen
    espacio al final en ClickUp ('1 - 10 ' y 'Whatsapp '), así que el cotejo
    normaliza los dos lados.
    """
    opciones: dict[str, str] = cfg.get("options") or {}
    if not opciones:
        raise ClickUpError(
            f"El dropdown {nombre!r} no tiene UUID de opciones en config.json. "
            f"Capturalos con GET /list/{{id}}/field antes de escribir."
        )
    if valor is None:
        return None
    texto = str(valor).strip()
    if texto in set(opciones.values()):
        return texto                                   # ya venía como UUID
    normalizadas = {k.strip().casefold(): v for k, v in opciones.items()}
    uuid = normalizadas.get(texto.casefold())
    if uuid is None:
        raise ClickUpError(
            f"Opción {valor!r} no existe en el dropdown {nombre!r}. "
            f"Opciones: {', '.join(repr(k) for k in opciones)}"
        )
    return uuid


def _decodificar_dropdown(cfg: dict, valor: Any) -> Any:
    """UUID u orderindex -> nombre de opción."""
    opciones: dict[str, str] = cfg.get("options") or {}
    if valor is None or not opciones:
        return valor
    for nombre, uuid in opciones.items():
        if uuid == valor:
            return nombre
    if isinstance(valor, int) or (isinstance(valor, str) and valor.isdigit()):
        indice = int(valor)
        nombres = list(opciones)
        if 0 <= indice < len(nombres):
            return nombres[indice]
    return valor


def _valor_para_api(nombre: str, valor: Any) -> Any:
    cfg = _cfg_campo(nombre)
    tipo = cfg["type"]
    if tipo == "dropdown":
        return _codificar_dropdown(nombre, cfg, valor)
    if tipo == "date":
        return to_ms(valor)
    if valor is None:
        return None
    return str(valor)


def _escribir_campo(task_id: str, nombre: str, valor: Any) -> None:
    """POST al endpoint dedicado de campo. PUT /task no escribe custom fields."""
    cfg = _cfg_campo(nombre)
    codificado = _valor_para_api(nombre, valor)
    _request("POST", f"/task/{task_id}/field/{cfg['id']}",
             json={"value": codificado})
    log.info("campo escrito · tarea %s · %s = %r%s", task_id, nombre, valor,
             f" (uuid {codificado})" if cfg["type"] == "dropdown" else "")


def get_field(task: dict, field_name: str) -> Any:
    """Lee un campo personalizado de una tarea ya cargada, por nombre.

    Resuelve nombre -> id vía config.json y decodifica dropdowns a su nombre de
    opción. Devuelve None si el campo no está poblado.
    """
    cfg = _cfg_campo(field_name)
    for campo in task.get("custom_fields") or []:
        if campo.get("id") != cfg["id"]:
            continue
        valor = campo.get("value")
        if valor in (None, ""):
            return None
        if cfg["type"] == "dropdown":
            return _decodificar_dropdown(cfg, valor)
        if cfg["type"] == "date":
            return int(valor)
        return valor
    return None


# --------------------------------------------------------------------------
# Tareas
# --------------------------------------------------------------------------

def create_task(list_id: str, name: str, custom_fields: dict | None = None,
                due_date: Any = None, status: str | None = None,
                priority: Any = None, description: str | None = None) -> dict:
    """Crea una tarea y escribe sus campos personalizados.

    Los campos van por el endpoint dedicado y no en el cuerpo del create: es el
    único camino que ClickUp respeta de forma consistente para dropdowns.
    """
    _assert_lista_escribible(list_id)

    cuerpo: dict[str, Any] = {"name": name}
    if description is not None:
        cuerpo["description"] = description
    if status is not None:
        cuerpo["status"] = status
    prioridad = _prioridad_a_entero(priority)
    if prioridad is not None:
        cuerpo["priority"] = prioridad
    if due_date is not None:
        cuerpo["due_date"] = to_ms(due_date)
        cuerpo["due_date_time"] = False

    tarea = _request("POST", f"/list/{list_id}/task", json=cuerpo)
    etiqueta = listas_conocidas().get(str(list_id), list_id)
    log.info("tarea creada · %s · %s · %s", tarea["id"], etiqueta, name)

    for campo, valor in (custom_fields or {}).items():
        if valor is not None:
            _escribir_campo(tarea["id"], campo, valor)

    return tarea


def update_task(task_id: str, custom_fields: dict | None = None,
                status: str | None = None, priority: Any = "__sin_cambio__") -> dict | None:
    """Actualiza status, prioridad y campos personalizados.

    priority acepta None de forma explícita para *borrar* la prioridad, que es
    un estado con significado propio en la sección 2. Por eso el centinela.
    """
    cuerpo: dict[str, Any] = {}
    if status is not None:
        cuerpo["status"] = status
    if priority != "__sin_cambio__":
        entero = _prioridad_a_entero(priority)
        cuerpo["priority"] = entero        # null limpia la prioridad

    tarea = None
    if cuerpo:
        tarea = _request("PUT", f"/task/{task_id}", json=cuerpo)
        log.info("tarea actualizada · %s · %s", task_id,
                 ", ".join(f"{k}={v!r}" for k, v in cuerpo.items()))

    for campo, valor in (custom_fields or {}).items():
        _escribir_campo(task_id, campo, valor)

    return tarea


def get_task(task_id: str) -> dict:
    """Lee una tarea. Siempre con include_custom_fields (sección 10)."""
    return _request("GET", f"/task/{task_id}",
                    params={"include_custom_fields": "true"})


def delete_task(task_id: str) -> None:
    _request("DELETE", f"/task/{task_id}")
    log.info("tarea borrada · %s", task_id)


def find_tasks(list_id: str, statuses: Iterable[str] | None = None,
               priorities: Iterable[Any] | None = None, due_before: Any = None,
               created_after: Any = None, include_closed: bool = False) -> list[dict]:
    """Lista tareas con paginación completa.

    ClickUp no filtra por prioridad del lado del servidor, así que ese filtro se
    aplica acá. Para pedir las tareas sin prioridad, incluí None en priorities.
    """
    params: list[tuple[str, Any]] = [
        ("include_closed", "true" if include_closed else "false"),
        ("include_custom_fields", "true"),
        ("subtasks", "true"),
    ]
    for estado in statuses or []:
        params.append(("statuses[]", estado))
    if due_before is not None:
        params.append(("due_date_lt", to_ms(due_before)))
    if created_after is not None:
        params.append(("date_created_gt", to_ms(created_after)))

    tareas: list[dict] = []
    pagina = 0
    while True:
        datos = _request("GET", f"/list/{list_id}/task",
                         params=params + [("page", pagina)])
        lote = datos.get("tasks", [])
        tareas.extend(lote)
        if datos.get("last_page") or not lote:
            break
        pagina += 1

    if priorities is not None:
        buscadas = {
            None if p is None else PRIORIDAD_POR_ENTERO.get(_prioridad_a_entero(p))
            for p in priorities
        }
        tareas = [t for t in tareas if prioridad_de(t) in buscadas]

    log.info("find_tasks · lista %s · %d tareas · %d páginas",
             list_id, len(tareas), pagina + 1)
    return tareas


# --------------------------------------------------------------------------
# Cabecera estructurada en campos de texto (sección 2.4)
# --------------------------------------------------------------------------

SEPARADOR = "---"
_RE_SEPARADOR = re.compile(r"^\s*-{3,}\s*$")
_RE_CLAVE = re.compile(r"^([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ0-9_]*)\s*:\s*(.*)$")


def parse_header(text: str | None) -> tuple[dict[str, str], str]:
    """Lee la cabecera CLAVE: valor y devuelve (campos, cuerpo libre).

    Formato de la sección 2.4: pares CLAVE: valor, luego una línea '---', luego
    texto libre. Si no hay separador, toma las líneas CLAVE: del arranque y para
    en la primera que no lo sea, para no perder datos de tareas escritas a mano.
    """
    if not text:
        return {}, ""
    lineas = text.splitlines()
    corte = next((i for i, l in enumerate(lineas) if _RE_SEPARADOR.match(l)), None)

    if corte is not None:
        cabecera, cuerpo = lineas[:corte], lineas[corte + 1:]
    else:
        i = 0
        while i < len(lineas) and _RE_CLAVE.match(lineas[i]):
            i += 1
        cabecera, cuerpo = lineas[:i], lineas[i:]

    campos: dict[str, str] = {}
    for linea in cabecera:
        m = _RE_CLAVE.match(linea)
        if m:
            campos[m.group(1).upper()] = m.group(2).strip()
    return campos, "\n".join(cuerpo).strip("\n")


def build_header(campos: dict[str, Any], cuerpo: str = "") -> str:
    """Operación inversa de parse_header. Omite claves vacías."""
    lineas = [f"{str(k).strip().upper()}: {v}"
              for k, v in (campos or {}).items() if v not in (None, "")]
    cuerpo = (cuerpo or "").strip("\n")
    if not lineas:
        return cuerpo
    return "\n".join(lineas) + f"\n{SEPARADOR}\n" + cuerpo


# --------------------------------------------------------------------------
# Nombre de tarea de SECUENCIA (sección 2.1)
# --------------------------------------------------------------------------

_RE_NOMBRE = re.compile(
    r"^\s*U3\s*·\s*([A-Za-z])-(\d+)\s*·\s*P(\d+)\s*·\s*([^·]+?)\s*·\s*(.+?)\s*$"
)


def parse_task_name(name: str) -> dict[str, Any] | None:
    """'U3 · B-0042 · P05 · Correo · Marcela Soriano' -> sus cinco partes.

    Devuelve None si el nombre no sigue la convención. contacto_id conserva el
    relleno de ceros porque así vive en el campo 'ID :'.
    """
    m = _RE_NOMBRE.match(name or "")
    if not m:
        return None
    return {
        "icp": m.group(1).upper(),
        "contacto_id": m.group(2),
        "paso": int(m.group(3)),
        "canal": m.group(4).strip(),
        "nombre": m.group(5).strip(),
    }


def build_task_name(icp: str, contacto_id: str, paso: int, canal: str,
                    nombre: str) -> str:
    """Inversa de parse_task_name, con el paso a dos dígitos."""
    return (f"U3 · {str(icp).upper()}-{contacto_id} · P{int(paso):02d} · "
            f"{canal} · {nombre}")


# --------------------------------------------------------------------------
# Test manual
# --------------------------------------------------------------------------

def _test_manual() -> int:
    """Crea una tarea en SECUENCIA del ICP B, le escribe el dropdown y la borra.

    Si el dropdown no se escribe, todo lo que se construya encima falla igual y
    sin síntoma visible. Por eso este test corre antes que nada.
    """
    logging.basicConfig(level=logging.INFO,
                        format="%(levelname)-7s %(message)s")
    lista = lists_for_icp("b")["secuencia"]
    fallos: list[str] = []

    def check(etiqueta: str, obtenido: Any, esperado: Any) -> None:
        ok = obtenido == esperado
        print(f"  [{'OK ' if ok else 'FALLA'}] {etiqueta}: "
              f"{obtenido!r}" + ("" if ok else f"  esperado {esperado!r}"))
        if not ok:
            fallos.append(etiqueta)

    print("\n=== Parsers, sin red ===")
    nombre = build_task_name("b", "0042", 5, "Correo", "Marcela Soriano")
    check("build_task_name", nombre, "U3 · B-0042 · P05 · Correo · Marcela Soriano")
    check("parse_task_name", parse_task_name(nombre),
          {"icp": "B", "contacto_id": "0042", "paso": 5, "canal": "Correo",
           "nombre": "Marcela Soriano"})

    cabecera = build_header(
        {"SENAL": "Plataforma en producción", "PLATAFORMA": "app.ejemplo.com",
         "DEVS_INTERNOS": 2, "RADAR": "2026-08-20", "CICLO": "2026-08-18"},
        "Distribuidora de equipo médico.\nSegundo párrafo.")
    campos, cuerpo = parse_header(cabecera)
    check("parse_header · claves", sorted(campos),
          ["CICLO", "DEVS_INTERNOS", "PLATAFORMA", "RADAR", "SENAL"])
    check("parse_header · DEVS_INTERNOS", campos["DEVS_INTERNOS"], "2")
    check("parse_header · cuerpo", cuerpo,
          "Distribuidora de equipo médico.\nSegundo párrafo.")
    check("round trip", build_header(campos, cuerpo), cabecera)
    check("parse_header · texto vacío", parse_header(None), ({}, ""))
    check("parse_header · sin cabecera", parse_header("solo texto"), ({}, "solo texto"))

    print("\n=== Escritura real en SECUENCIA ICP B ===")
    tarea_id = None
    try:
        tarea = create_task(
            list_id=lista,
            name="U3 · B-9999 · P05 · Correo · TEST clickup_helper",
            status="draft",
            description="Tarea de prueba de clickup_helper.py. Se borra sola.",
            custom_fields={"ID :": "B-9999",
                           "ID de correo :": "B-9999-P05",
                           "Steps secuencia :": 5},
        )
        tarea_id = tarea["id"]

        update_task(tarea_id, priority="urgent")

        leida = get_task(tarea_id)
        check("status", leida["status"]["status"], "draft")
        check("prioridad", prioridad_de(leida), "urgent")
        check("Steps secuencia : (dropdown)", get_field(leida, "Steps secuencia :"), "5")
        check("ID :", get_field(leida, "ID :"), "B-9999")
        check("ID de correo :", get_field(leida, "ID de correo :"), "B-9999-P05")
        check("parse del nombre leído",
              (parse_task_name(leida["name"]) or {}).get("paso"), 5)

        encontradas = find_tasks(lista, statuses=["draft"], priorities=["urgent"])
        check("find_tasks la encuentra",
              any(t["id"] == tarea_id for t in encontradas), True)

        update_task(tarea_id, priority=None)
        check("prioridad se puede limpiar", prioridad_de(get_task(tarea_id)), None)

    finally:
        if tarea_id:
            delete_task(tarea_id)
            try:
                get_task(tarea_id)
                fallos.append("la tarea sobrevivió al borrado")
                print("  [FALLA] borrado: la tarea sigue existiendo")
            except ClickUpError:
                print("  [OK ] borrado: la tarea ya no existe")

    print()
    if fallos:
        print(f"RESULTADO: {len(fallos)} falla(s) -> {', '.join(fallos)}")
        return 1
    print("RESULTADO: todo OK. El dropdown se escribe por UUID correctamente.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_test_manual())
