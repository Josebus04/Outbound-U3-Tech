#!/usr/bin/env python3
"""Motor de cadencia: contactos nuevos -> 14 tareas en SECUENCIA.

Lee CONTACTOS del ICP con status "nuevo" y despliega la cadencia de 14 pasos en
la lista SECUENCIA del mismo ICP. El script decide las fechas; el contenido de
los correos lo escribe generate_emails.py después.

Las tareas de LinkedIn y Llamada nacen con el guion completo en la descripción.
Las de Correo nacen sin Asunto ni Cuerpo, a propósito.

Referencia: workflows/outbound_u3tech_v2.md, secciones 2, 5 (prompt 5) y 6.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
from datetime import date, timedelta
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import clickup_helper as cu

log = logging.getLogger("cadencia")

# --------------------------------------------------------------------------
# La cadencia — sección 5, prompt 5 del workflow
# --------------------------------------------------------------------------

CADENCIA: list[tuple[int, int, str, str]] = [
    (1,  0,  "LinkedIn", "Solicitud de conexión personalizada. Mención específica de su perfil o empresa, sin pitch."),
    (2,  0,  "Correo",   "E1 apertura: problema detonante más solución en una frase."),
    (3,  2,  "LinkedIn", "Engagement pasivo: like o comentario en algo reciente."),
    (4,  3,  "Llamada",  "Llamada 1 en frío. Opener con name drop, 20 segundos, problema, solución, CTA de 30 min."),
    (5,  5,  "Correo",   "E2 caso de uso. Ángulo distinto al E1."),
    (6,  7,  "LinkedIn", "DM. Retoma el problema en versión corta y referencia el caso."),
    (7,  9,  "Llamada",  "Llamada 2. Si no contesta, voicemail de 20 segundos."),
    (8,  11, "Correo",   "E3 lead magnet: Radar para ICP B, Blueprint para ICP A."),
    (9,  13, "LinkedIn", "Comentario con valor en su contenido."),
    (10, 15, "Llamada",  "Llamada 3. Referenciar contacto previo si hubo apertura."),
    (11, 17, "Correo",   "E4 prueba social más fuerte, segundo caso por situación."),
    (12, 20, "LinkedIn", "DM con pregunta abierta y específica."),
    (13, 23, "Llamada",  "Breakup call. Tono honesto, cierre digno."),
    (14, 25, "Correo",   "Breakup email. Deja la puerta abierta sin presionar."),
]

DEFAULT_LIMIT = 15
TOPE_LIMIT = 25

# Insumos de la sección 6 del workflow, para armar los guiones.
IMAN = {"a": "Blueprint de MVP en 48 horas, sin costo",
        "b": "Radar de Exposición Digital, sin costo, en 72 horas"}
PROMESA = {
    "a": ("Somos el equipo técnico que todavía no tienes. Producto, desarrollo y "
          "seguridad en un solo contrato, para que lances en semanas y no en meses."),
    "b": ("Entramos donde tu equipo de tecnología no alcanza. Construimos, auditamos "
          "y aseguramos, y todo queda a tu nombre y en tu infraestructura."),
}
DOLORES = {
    "a": ["no puede verificar si le están viendo la cara",
          "el freelancer se enfría a las dos semanas",
          "ya le dijo a todo el mundo que iba a lanzar"],
    "b": ["alguien del equipo construyó algo con IA y nadie lo revisó",
          "si el proveedor se va se quedan sin nada, todo vive en infraestructura ajena",
          "cada llamada de avance son capturas de pantalla sin forma de verificar",
          "la plataforma creció por parches y cada cambio tarda más que el anterior"],
}
TONO_PERFIL = {
    "decisor": "costo de no actuar, riesgo, continuidad del negocio",
    "champion": "le facilitás el trabajo y le das un documento con nuestra marca "
                "que puede circular hacia arriba",
    "validador": "operación sin fricción para su equipo",
}
PROHIBIDO = ("No nombrar clientes con nombre propio. No afirmar certificación "
             "PCI-DSS, ISO 27001 ni SOC 2. No inventar métricas. No mencionar precios.")


# --------------------------------------------------------------------------
# Fechas — trabajo del script, no de Claude
# --------------------------------------------------------------------------

def dia_habil(inicio: date, offset: int) -> date:
    """Suma `offset` días hábiles a `inicio`, saltando sábados y domingos.

    El offset se cuenta en días hábiles, no en días calendario. Si se contaran
    calendario y después se empujara el fin de semana al lunes, dos pasos con
    offsets distintos podrían caer el mismo día y la cadencia perdería su
    espaciado. Contando hábiles, cada offset distinto cae en un día distinto y
    el orden de los 14 pasos se conserva siempre.

    Si la fecha de arranque cae en fin de semana, se corre al lunes.
    """
    actual = inicio
    while actual.weekday() >= 5:                 # 5 = sábado, 6 = domingo
        actual += timedelta(days=1)
    restantes = offset
    while restantes > 0:
        actual += timedelta(days=1)
        if actual.weekday() < 5:
            restantes -= 1
    return actual


# --------------------------------------------------------------------------
# Lectura del contacto
# --------------------------------------------------------------------------

# En ClickUp conviven hoy tres formas del campo 'ID :': 'B-0042' como manda la
# sección 2.1, 'ICPB-100' heredado del sistema anterior, y el Apollo ID crudo en
# hexadecimal. De las dos primeras se puede derivar el correlativo; de la tercera
# no, y esos contactos se reportan en vez de enrolarse con un nombre inventado.
_RE_ID_CONTACTO = re.compile(r"^(?:ICP)?\s*([AB])[-_ ]?(\d+)$", re.I)


def id_de_contacto(tarea: dict, icp: str) -> tuple[str, str] | None:
    """Devuelve (id tal como está en ClickUp, correlativo {ICP}-NNNN).

    None si el 'ID :' está vacío, es de otro ICP, o no contiene un correlativo
    del que se pueda derivar el nombre de tarea de la sección 2.1.
    """
    crudo = str(cu.get_field(tarea, "ID :") or "").strip()
    if not crudo:
        return None
    if m := _RE_ID_CONTACTO.match(crudo):
        if m.group(1).upper() != icp.upper():
            return None
        return crudo, f"{icp.upper()}-{int(m.group(2)):04d}"
    if re.fullmatch(r"\d+", crudo):
        return crudo, f"{icp.upper()}-{int(crudo):04d}"
    return None


def nombre_de_contacto(tarea: dict) -> str:
    """La tarea de CONTACTOS se llama '{Empresa} · {Nombre}'. Saca el nombre."""
    partes = [p.strip() for p in str(tarea.get("name", "")).split("·")]
    return partes[-1] if len(partes) > 1 and partes[-1] else str(tarea.get("name", "")).strip()


def empresa_de_contacto(tarea: dict) -> str:
    if valor := cu.get_field(tarea, "Empresa:"):
        return str(valor)
    partes = [p.strip() for p in str(tarea.get("name", "")).split("·")]
    return partes[0] if len(partes) > 1 else ""


def perfil_de_contacto(tarea: dict) -> str:
    """El perfil vive en la prioridad nativa (sección 2.3). La cabecera respalda."""
    por_prioridad = {"urgent": "decisor", "high": "champion", "normal": "validador"}
    if perfil := por_prioridad.get(cu.prioridad_de(tarea) or ""):
        return perfil
    campos, _ = cu.parse_header(cu.get_field(tarea, "Contexto de la persona :"))
    return str(campos.get("PERFIL", "validador")).strip().casefold() or "validador"


# --------------------------------------------------------------------------
# Guiones — deterministas, armados con los insumos de la sección 6
# --------------------------------------------------------------------------

def construir_descripcion(paso: int, canal: str, objetivo: str, icp: str,
                          nombre: str, empresa: str, perfil: str,
                          cargo: str, senal: str) -> str:
    """Descripción de la tarea. Correo lleva solo el objetivo; los otros, guion."""
    encabezado = f"OBJETIVO\n{objetivo}\n"

    if canal == "Correo":
        return (encabezado +
                "\nEl Asunto y el Cuerpo los redacta generate_emails.py. "
                "No los escribas a mano.\n"
                f"\nCONTACTO\n{nombre} · {cargo or 'cargo no registrado'} · {empresa}\n"
                f"Perfil {perfil} · tono: {TONO_PERFIL.get(perfil, '')}")

    ficha = (f"\nCONTACTO\n{nombre} · {cargo or 'cargo no registrado'} · {empresa}\n"
             f"Perfil {perfil} · tono: {TONO_PERFIL.get(perfil, '')}\n"
             f"Señal registrada: {senal or 'ninguna'}\n"
             f"Imán de esta cadencia: {IMAN[icp]}\n")

    if canal == "Llamada":
        guion = (
            "\nGUION\n"
            "1. Opener con name drop. Presentate y decí de dónde salió el contacto.\n"
            "2. Veinte segundos, no más: el problema primero, la solución después.\n"
            f"   Problema típico de este ICP: {DOLORES[icp][0]}.\n"
            f"   Promesa: {PROMESA[icp]}\n"
            "3. Una sola pregunta de cierre: llamada de 30 minutos.\n"
            "\nSi no contesta: voicemail de 20 segundos con el mismo opener y el CTA.\n"
        )
    else:                                        # LinkedIn
        guion = (
            "\nGUION\n"
            f"1. Arrancá con algo concreto y verificable de {empresa} o de su perfil.\n"
            "2. Una sola idea, sin pitch y sin adjuntos.\n"
            f"   Ángulo del ICP: {DOLORES[icp][0]}.\n"
            "3. Cerrá con una pregunta abierta o no cierres nada, según el paso.\n"
        )

    reglas = ("\nREGLAS\n"
              "Español neutro con tuteo, nunca voseo. Sin guiones largos ni medios; "
              "los rangos se escriben '2 a 4'.\n" + PROHIBIDO)
    return encabezado + ficha + guion + reglas


# --------------------------------------------------------------------------
# Enrolamiento
# --------------------------------------------------------------------------

def pasos_ya_creados(list_id: str) -> set[str]:
    """IDs de correo ya presentes en SECUENCIA, para no duplicar pasos."""
    vistos = {cu.get_field(t, "ID de correo :")
              for t in cu.find_tasks(list_id, include_closed=True)}
    vistos.discard(None)
    return {str(v) for v in vistos}


def plan_de_contacto(contacto: dict, icp: str, arranque: date) -> dict[str, Any] | None:
    """Arma, sin escribir nada, las 14 tareas que le tocan a un contacto."""
    resuelto = id_de_contacto(contacto, icp)
    if resuelto is None:
        return None
    id_crudo, contacto_id = resuelto

    nombre = nombre_de_contacto(contacto)
    empresa = empresa_de_contacto(contacto)
    perfil = perfil_de_contacto(contacto)
    campos, _ = cu.parse_header(cu.get_field(contacto, "Contexto de la persona :"))
    senal = campos.get("SENAL", "")
    cargo = campos.get("CARGO", "")

    tareas = []
    for paso, offset, canal, objetivo in CADENCIA:
        tareas.append({
            "paso": paso,
            "canal": canal,
            "name": cu.build_task_name(icp, contacto_id.split("-", 1)[1],
                                       paso, canal, nombre),
            "id_crudo": id_crudo,
            "due_date": dia_habil(arranque, offset),
            "offset": offset,
            "descripcion": construir_descripcion(paso, canal, objetivo, icp,
                                                 nombre, empresa, perfil,
                                                 cargo, senal),
            "campos": {
                # 'ID :' va tal como vive en CONTACTOS: es la llave con la que
                # generate_emails.py va a encontrar al contacto. El nombre de
                # tarea usa el correlativo normalizado de la sección 2.1.
                "ID :": id_crudo,
                "ID de correo :": f"{contacto_id}-P{paso:02d}",
                "Steps secuencia :": paso,
            },
        })
    return {"task_id": contacto["id"], "contacto_id": contacto_id,
            "id_crudo": id_crudo, "nombre": nombre, "empresa": empresa,
            "perfil": perfil, "tareas": tareas}


def enrolar(icp: str, limite: int, dry_run: bool) -> int:
    listas = cu.lists_for_icp(icp)
    hoy = date.today()

    nuevos = cu.find_tasks(listas["contactos"], statuses=["nuevo"])
    if not nuevos:
        print("No hay contactos con status 'nuevo' en el ICP "
              f"{icp.upper()}. Nada que enrolar.")
        return 0

    seleccion = nuevos[:limite]
    ya_creados = pasos_ya_creados(listas["secuencia"])

    print(f"\n{'=' * 74}")
    print(f"{'DRY RUN · ' if dry_run else ''}Cadencia · ICP {icp.upper()} · "
          f"{len(nuevos)} contacto(s) nuevo(s), tomo {len(seleccion)}")
    print(f"Arranque {hoy.isoformat()} ({'fin de semana, corre al lunes' if hoy.weekday() >= 5 else 'día hábil'})")
    print(f"{'=' * 74}")
    if dry_run:
        print("Solo lectura de ClickUp. No se crea ni se modifica ninguna tarea.\n")

    enrolados = creadas = saltadas = errores = 0
    sin_id: list[tuple[str, str]] = []

    for contacto in seleccion:
        plan = plan_de_contacto(contacto, icp, hoy)
        if plan is None:
            sin_id.append((contacto.get("name", "?"),
                           str(cu.get_field(contacto, "ID :") or "<vacio>")))
            continue

        etiqueta = plan["contacto_id"]
        if plan["id_crudo"] != plan["contacto_id"]:
            etiqueta = f"{plan['contacto_id']}  (ID : queda como '{plan['id_crudo']}')"
        print(f"\n{etiqueta} · {plan['nombre']} · {plan['empresa']} "
              f"· perfil {plan['perfil']}")

        creadas_contacto = 0
        for t in plan["tareas"]:
            marca = t["campos"]["ID de correo :"]
            if marca in ya_creados:
                saltadas += 1
                print(f"    P{t['paso']:02d} {t['canal']:9} {t['due_date']}  "
                      f"ya existe, se salta")
                continue

            if dry_run:
                print(f"    P{t['paso']:02d} {t['canal']:9} "
                      f"{t['due_date']} {t['due_date'].strftime('%a')}  "
                      f"+{t['offset']:>2}d  {t['name']}")
                creadas_contacto += 1
                continue

            try:
                cu.create_task(
                    list_id=listas["secuencia"],
                    name=t["name"],
                    status="draft",
                    priority=None,
                    description=t["descripcion"],
                    custom_fields=t["campos"],
                )
                ya_creados.add(marca)
                creadas_contacto += 1
                print(f"    P{t['paso']:02d} {t['canal']:9} {t['due_date']}  creada")
            except cu.ClickUpError as exc:
                errores += 1
                log.error("falló %s: %s", t["name"], exc)
                print(f"    P{t['paso']:02d} {t['canal']:9} ERROR: {exc}")

        creadas += creadas_contacto
        if creadas_contacto:
            enrolados += 1

        if not dry_run and creadas_contacto:
            try:
                cu.update_task(plan["task_id"], status="intentando",
                               custom_fields={"Fecha de Última Interacción":
                                              cu.to_ms(hoy)})
            except cu.ClickUpError as exc:
                errores += 1
                log.error("no pude cerrar el contacto %s: %s", plan["contacto_id"], exc)

    if sin_id:
        print(f"\n{'!' * 74}")
        print(f"{len(sin_id)} contacto(s) NO se enrolaron: el campo 'ID :' no trae")
        print("un correlativo del que se pueda derivar el nombre de la sección 2.1.")
        print("Se ven así:")
        for nombre_tarea, valor in sin_id[:5]:
            print(f"    {nombre_tarea[:42]:44} ID : = {valor}")
        if len(sin_id) > 5:
            print(f"    ... y {len(sin_id) - 5} más")
        print("Hay que decidir qué ID llevan antes de poder enrolarlos.")
        print("!" * 74)

    print(f"\n{'-' * 74}")
    print(f"Contactos enrolados : {enrolados}")
    print(f"Tareas creadas      : {creadas}{'  (simuladas)' if dry_run else ''}")
    if saltadas:
        print(f"Pasos ya existentes : {saltadas}")
    print(f"Sin ID derivable    : {len(sin_id)}")
    print(f"Errores             : {errores}")
    if dry_run:
        print("\nPara ejecutarlo de verdad, quitá --dry-run.")
    elif enrolados:
        print("\nLos contactos enrolados quedaron en 'intentando' con la fecha de hoy.")
        print("Los correos nacen sin Asunto ni Cuerpo: los llena generate_emails.py.")
    return 1 if errores else 0


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Despliega la cadencia de 14 pasos para contactos nuevos.")
    parser.add_argument("--icp", required=True, choices=["a", "b"])
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                        help=f"contactos a enrolar (default {DEFAULT_LIMIT}, "
                             f"tope {TOPE_LIMIT})")
    parser.add_argument("--dry-run", action="store_true",
                        help="imprime la cadencia completa sin escribir nada")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)-7s %(message)s")

    if args.limit < 1:
        parser.error("--limit tiene que ser 1 o más")

    if args.limit > TOPE_LIMIT and not args.dry_run:
        print(f"--limit {args.limit} supera el tope de {TOPE_LIMIT}. "
              f"Serían {args.limit * len(CADENCIA)} tareas en SECUENCIA.")
        if input("Escribí CONFIRMO para seguir: ").strip() != "CONFIRMO":
            print("Cancelado.")
            return 1

    try:
        return enrolar(args.icp, args.limit, args.dry_run)
    except cu.ClickUpError as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
