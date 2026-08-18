#!/usr/bin/env python3
"""Tablero de una pantalla del estado de la máquina de prospección.

Solo lectura. No escribe nada en ClickUp; lo único que persiste es una foto de
los números en .tmp/, para poder mostrar el delta contra la corrida anterior.

Referencia: workflows/outbound_u3tech_v2.md, secciones 2, 5 (prompt 8) y 12.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import clickup_helper as cu

log = logging.getLogger("tablero")

FOTO = cu.RAIZ / ".tmp" / "system_status.json"
META_CONVERSION = 15.0            # sección 12: el Radar convierte arriba del 15%

# Estado lógico de SECUENCIA, sección 2.2.
ESTADOS = ["sin revisar", "aprobado", "descartado", "ejecutado"]
CANALES = ["Correo", "LinkedIn", "Llamada"]


def _ms_a_fecha(valor: Any) -> date | None:
    try:
        return datetime.fromtimestamp(int(valor) / 1000, timezone.utc).date()
    except (TypeError, ValueError):
        return None


def estado_logico(tarea: dict) -> str:
    """draft + prioridad -> el estado que codifica la sección 2.2."""
    if tarea["status"]["status"].casefold() == "complete":
        return "ejecutado"
    return {"urgent": "aprobado", "low": "descartado"}.get(
        cu.prioridad_de(tarea) or "", "sin revisar")


def _fecha_de_envio(tarea: dict) -> date | None:
    """Cuándo salió el correo. 'Fecha de envío :' manda; date_done respalda."""
    crudo = str(cu.get_field(tarea, "Fecha de envío :") or "").strip()
    if crudo:
        for formato in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(crudo[:19], formato).date()
            except ValueError:
                continue
        if m := re.search(r"\d{4}-\d{2}-\d{2}", crudo):
            return date.fromisoformat(m.group())
    return _ms_a_fecha(tarea.get("date_done") or tarea.get("date_updated"))


# --------------------------------------------------------------------------
# Cálculo
# --------------------------------------------------------------------------

def medir(icp: str) -> dict[str, Any]:
    listas = cu.lists_for_icp(icp)
    hoy = date.today()
    hace_7 = hoy - timedelta(days=7)

    empresas = cu.find_tasks(listas["empresas"], include_closed=True)
    contactos = cu.find_tasks(listas["contactos"], include_closed=True)
    secuencia = cu.find_tasks(listas["secuencia"], include_closed=True)

    # --- EMPRESAS ---
    est_empresas = Counter(t["status"]["status"] for t in empresas)
    aprobadas_pendientes = sum(
        1 for t in empresas
        if t["status"]["status"].casefold() == "por ser contactado"
        and cu.prioridad_de(t) == "urgent")

    # --- CONTACTOS ---
    est_contactos = Counter(t["status"]["status"] for t in contactos)

    # --- SECUENCIA ---
    por_estado = Counter()
    por_canal = Counter()
    canal_estado = Counter()
    sin_convencion = 0
    vencidas = []
    for t in secuencia:
        estado = estado_logico(t)
        por_estado[estado] += 1
        partes = cu.parse_task_name(t.get("name", ""))
        canal = partes["canal"] if partes else None
        if canal in CANALES:
            por_canal[canal] += 1
            canal_estado[(canal, estado)] += 1
        else:
            sin_convencion += 1
        vence = _ms_a_fecha(t.get("due_date"))
        if vence and vence < hoy and estado != "ejecutado":
            vencidas.append((vence, canal or "?", t.get("name", "")))
    vencidas.sort()

    # --- Correos enviados últimos 7 días ---
    enviados_7d = 0
    for t in secuencia:
        partes = cu.parse_task_name(t.get("name", ""))
        if not partes or partes["canal"] != "Correo":
            continue
        salio = cu.get_field(t, "Gmail thread ID :") or \
            t["status"]["status"].casefold() == "complete"
        if not salio:
            continue
        cuando = _fecha_de_envio(t)
        if cuando and cuando >= hace_7:
            enviados_7d += 1

    # --- Métrica de control, sección 12 ---
    radares = radares_7d = 0
    for t in empresas:
        campos, _ = cu.parse_header(cu.get_field(t, "Contexto de Empresa :"))
        crudo = str(campos.get("RADAR", "")).strip()
        if not crudo or crudo.casefold() in ("pendiente", "no", "-"):
            continue
        radares += 1
        try:
            if date.fromisoformat(crudo[:10]) >= hace_7:
                radares_7d += 1
        except ValueError:
            pass

    # Proxies: no hay campo nativo para respuesta ni para reunión agendada.
    # Se usa el avance de status de CONTACTOS y se marca como proxy en pantalla.
    respuestas = sum(v for k, v in est_contactos.items()
                     if k.casefold() in ("conectado", "calificado", "no calificado"))
    llamadas = sum(v for k, v in est_contactos.items() if k.casefold() == "calificado")
    conversion = (llamadas / radares * 100) if radares else None

    return {
        "empresas_total": len(empresas),
        "empresas_por_status": dict(est_empresas),
        "aprobadas_pendientes": aprobadas_pendientes,
        "contactos_total": len(contactos),
        "contactos_por_status": dict(est_contactos),
        "secuencia_total": len(secuencia),
        "secuencia_por_estado": {e: por_estado[e] for e in ESTADOS},
        "secuencia_por_canal": {c: por_canal[c] for c in CANALES},
        "secuencia_canal_estado": {f"{c}|{e}": canal_estado[(c, e)]
                                   for c in CANALES for e in ESTADOS},
        "secuencia_sin_convencion": sin_convencion,
        "vencidas": len(vencidas),
        "vencidas_detalle": [(f.isoformat(), c, n) for f, c, n in vencidas[:5]],
        "correos_7d": enviados_7d,
        "radares": radares,
        "radares_7d": radares_7d,
        "respuestas": respuestas,
        "llamadas": llamadas,
        "conversion": conversion,
    }


# --------------------------------------------------------------------------
# Render
# --------------------------------------------------------------------------

def _delta(actual: Any, previo: Any) -> str:
    if previo is None or not isinstance(actual, (int, float)) or actual == previo:
        return ""
    d = actual - previo
    return f"  {'+' if d > 0 else ''}{d:g}"


def _resumen(conteo: dict[str, int], orden: list[str] | None = None) -> str:
    if not conteo:
        return "—"
    claves = orden or sorted(conteo, key=lambda k: -conteo[k])
    partes = [f"{k} {conteo.get(k, 0)}" for k in claves if conteo.get(k, 0)]
    return " · ".join(partes) if partes else "—"


def render(icp: str, m: dict, previo: dict | None) -> None:
    p = previo or {}
    def d(clave: str) -> str:
        return _delta(m.get(clave), p.get(clave))

    print(f"\n  ICP {icp.upper()}")
    print(f"    EMPRESAS   {m['empresas_total']:>4}{d('empresas_total'):<6} "
          f"{_resumen(m['empresas_por_status'])}")
    marca = " <-- listas para --phase contactos" if m["aprobadas_pendientes"] else ""
    print(f"               {'':>4}       aprobadas pendientes de bajar contactos: "
          f"{m['aprobadas_pendientes']}{d('aprobadas_pendientes')}{marca}")

    print(f"    CONTACTOS  {m['contactos_total']:>4}{d('contactos_total'):<6} "
          f"{_resumen(m['contactos_por_status'])}")

    print(f"    SECUENCIA  {m['secuencia_total']:>4}{d('secuencia_total'):<6} "
          f"{_resumen(m['secuencia_por_estado'], ESTADOS)}")
    if m["secuencia_total"]:
        for canal in CANALES:
            if not m["secuencia_por_canal"].get(canal):
                continue
            detalle = " · ".join(
                f"{e} {m['secuencia_canal_estado'][f'{canal}|{e}']}"
                for e in ESTADOS if m["secuencia_canal_estado"][f"{canal}|{e}"])
            print(f"               {'':>4}       {canal:9} "
                  f"{m['secuencia_por_canal'][canal]:>3}   {detalle}")
    if m["secuencia_sin_convencion"]:
        print(f"               {'':>4}       nombres fuera de convención: "
              f"{m['secuencia_sin_convencion']}")

    aviso = "  <-- atrasadas" if m["vencidas"] else ""
    print(f"    VENCIDAS   {m['vencidas']:>4}{d('vencidas'):<6} sin ejecutar{aviso}")
    for fecha, canal, nombre in m["vencidas_detalle"]:
        print(f"               {'':>4}       {fecha}  {canal:9} {nombre[:44]}")

    print(f"    ENVÍOS     {m['correos_7d']:>4}{d('correos_7d'):<6} "
          f"correos en los últimos 7 días")

    conv = "—" if m["conversion"] is None else f"{m['conversion']:.0f}%"
    juicio = ""
    if m["conversion"] is not None:
        juicio = ("  POR ENCIMA DE LA META" if m["conversion"] >= META_CONVERSION
                  else f"  bajo la meta de {META_CONVERSION:.0f}%")
    print(f"    CONTROL    radares {m['radares']}{d('radares')} "
          f"(7d {m['radares_7d']}) · respuestas {m['respuestas']}{d('respuestas')} "
          f"· llamadas {m['llamadas']}{d('llamadas')}")
    print(f"               conversión Radar a llamada: {conv}{juicio}")


def leer_foto() -> dict:
    try:
        return json.loads(FOTO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def guardar_foto(datos: dict) -> None:
    FOTO.parent.mkdir(parents=True, exist_ok=True)
    FOTO.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Tablero de una pantalla. Solo lectura.")
    parser.add_argument("--icp", choices=["a", "b", "ambos"], default="ambos")
    parser.add_argument("--last", action="store_true",
                        help="muestra el delta contra la foto de la corrida anterior")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)-7s %(message)s")

    icps = ["a", "b"] if args.icp == "ambos" else [args.icp]
    anterior = leer_foto()

    hoy = date.today()
    encabezado = f"  U3 TECH · máquina de prospección · {hoy.isoformat()}"
    if args.last and anterior.get("fecha"):
        encabezado += f"    Δ contra {anterior['fecha']}"
    print(f"\n{'═' * 78}\n{encabezado}\n{'═' * 78}")

    try:
        medidas = {icp: medir(icp) for icp in icps}
    except cu.ClickUpError as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1

    for icp in icps:
        previo = (anterior.get("icp", {}).get(icp)
                  if args.last and anterior.get("fecha") != hoy.isoformat() else None)
        render(icp, medidas[icp], previo)

    print(f"\n{'─' * 78}")
    print("  respuestas y llamadas son PROXY: se leen del avance de status en")
    print("  CONTACTOS porque no hay campo nativo para respuesta ni para reunión")
    print("  agendada. Quedan firmes cuando se resuelva la sección 11 del workflow.")
    if not args.last:
        print("  Corré con --last para ver el movimiento contra la semana pasada.")
    print(f"{'─' * 78}")

    foto = leer_foto()
    foto.setdefault("icp", {}).update(medidas)
    foto["fecha"] = hoy.isoformat()
    try:
        guardar_foto(foto)
    except OSError as exc:
        log.warning("no pude guardar la foto en %s: %s", FOTO, exc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
