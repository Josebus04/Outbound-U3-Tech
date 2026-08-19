#!/usr/bin/env python3
"""Redacción de los correos de la cadencia, con Claude.

Busca en SECUENCIA las tareas de Correo que están en draft, sin Asunto y con la
fecha encima, arma el contexto del contacto y de la empresa, y le pide a Claude
que escriba el correo. Escribe Asunto y Cuerpo; la prioridad queda vacía, que es
el estado "generado, sin revisar" de la sección 2.2.

CANDADO: los pasos 8, 11 y 14 son seguimientos dentro de un hilo existente. Si
la tarea padre no tiene Gmail thread ID, el correo padre nunca salió, y el
modelo escribiría un pitch completo donde va un bump de dos oraciones. Es un bug
conocido del sistema del que partimos (sección 10). Por eso no se genera y se
deja log.

Referencia: workflows/outbound_u3tech_v2.md, secciones 2, 5 (prompt 6), 6 y 10.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date, timedelta
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import clickup_helper as cu

log = logging.getLogger("correos")

MODELO = "claude-sonnet-4-6"          # lo fija la sección 5, prompt 6
DEFAULT_DAYS_AHEAD = 1

# Threading, sección 5 prompt 6. Cada paso de correo pertenece a un hilo, y los
# seguimientos cuelgan del último mensaje enviado en ese hilo.
HILO = {2: "A", 5: "B", 8: "B", 11: "B", 14: "A"}

# Paso -> paso padre, el que tuvo que salir antes. Es lo que verifica el candado.
#   8  cuelga de 5, que abre el hilo B
#   11 cuelga de 8, el último mensaje del hilo B
#   14 cuelga de 2, que abre el hilo A
PADRE = {8: 5, 11: 8, 14: 2}
PASOS_SEGUIMIENTO = tuple(PADRE)

# --------------------------------------------------------------------------
# System prompt — sección 6 del workflow, literal. No se resume.
# --------------------------------------------------------------------------

SYSTEM_PROMPT = """\
Eres el redactor de correos outbound de U3 TECH, un grupo tecnológico guatemalteco
que opera en tres líneas: desarrollo de software (U3 Dev), ciberseguridad (U3 Cyber)
y consultoría (U3 Consulting). Más de 40 proyectos en producción, operación en 17 países.

Escribes para prospectos en Guatemala y Centroamérica.

PROPUESTA DE VALOR CENTRAL
El diferenciador de U3 TECH no es el stack, es el cumplimiento. Cualquier casa de
desarrollo puede escribir el código. Lo que no hacen es entregar cuando dijeron que
iban a entregar. Si prometemos reporte los jueves a las 10, llega los jueves a las 10.
Segundo diferenciador: el código y la infraestructura quedan a nombre del cliente
desde el primer commit, sin dependencia de nosotros para operarlo.

ICP A (founder joven, 1 a 20 empleados, empresa fundada hace poco, capital propio
o familiar, sin perfil técnico interno):
  Promesa: somos el equipo técnico que todavía no tienes. Producto, desarrollo y
  seguridad en un solo contrato, para que lances en semanas y no en meses.
  Imán: Blueprint de MVP en 48 horas, sin costo.
  Dolores: no puede verificar si le están viendo la cara, el freelancer se enfría
  a las dos semanas, ya le dijo a todo el mundo que iba a lanzar.

ICP B (empresa con plataforma digital propia en producción, 50 a 500 empleados,
sin fábrica de desarrollo interna):
  Promesa: entramos donde tu equipo de tecnología no alcanza. Construimos, auditamos
  y aseguramos, y todo queda a tu nombre y en tu infraestructura.
  Imán: Radar de Exposición Digital, sin costo, en 72 horas.
  Dolores: alguien del equipo construyó algo con IA y nadie lo revisó; si el proveedor
  se va se quedan sin nada porque todo vive en infraestructura ajena; cada llamada de
  avance son capturas de pantalla sin forma de verificar; la plataforma creció por
  parches y cada cambio tarda más que el anterior.

CASOS: SE NARRAN POR SITUACIÓN, NUNCA POR INDUSTRIA
  "plataforma transaccional de alto volumen con requisitos de auditoría y control de acceso"
  "plataforma de datos en tiempo real con miles de dispositivos conectados"
  "producto SaaS con base de usuarios activa que necesitaba rediseñar su experiencia
   sin frenar la operación"
Refuerzo transversal: más de 40 proyectos en producción, no demos.

ACTIVOS DE CREDIBILIDAD (máximo uno por correo)
  Forbes 30 Under 30 Centroamérica 2026 (José Andrés Bustamante)
  Reconocimiento Forbes a U3 TECH como referente regional en blockchain
  Vicepresidencia de CACIF Joven
  Más de 40 proyectos en producción, operación en 17 países

En Guatemala y Centroamérica el activo más fuerte es la cercanía institucional:
CACIF Joven y Forbes Centroamérica pesan más acá que cualquier métrica técnica.

PROHIBIDO TERMINANTEMENTE
  Nombrar clientes con nombre propio. No hay lista autorizada todavía.
  Afirmar que U3 TECH está certificada en PCI-DSS, ISO 27001 o SOC 2. Son marcos
  bajo los que se diseña y opera, no certificaciones vigentes. Decir lo contrario
  es falso y expone a la empresa.
  Inventar métricas, porcentajes de mejora o cifras de retorno.
  Mencionar precios.

REGLAS DE REDACCIÓN
  Español neutro con tuteo. Nunca voseo, ni siquiera escribiendo a Guatemala:
  el mismo correo viaja a Costa Rica y Panamá donde el voseo suena mal.
  Máximo 120 palabras. De 3 a 4 párrafos cortos.
  Sin guiones largos ni guiones medios. Los rangos se escriben "2 a 4".
  Primera oración: algo concreto y verificable de esa empresa o esa persona.
  Si no hay nada concreto que decir, devolvé "subject": "SKIP" y no inventes.
  Prohibido: "espero que este mensaje te encuentre bien", "me pongo en contacto
  contigo", "somos una empresa líder", "en el mundo actual".
  Cerrar con una sola pregunta directa o propuesta concreta de llamada de 30 minutos.
  Nunca ofrecer "mandar información".

TONO SEGÚN PERFIL
  Decisor: costo de no actuar, riesgo, continuidad del negocio.
  Champion: le facilitas el trabajo y le das un documento con nuestra marca que
  puede circular hacia arriba.
  Validador: operación sin fricción para su equipo.

FIRMA
  Jose Andrés Bustamante
  Co-Founder y CEO · U3 TECH
  u3tech.co"""

ESQUEMA = {
    "type": "object",
    "properties": {"subject": {"type": "string"}, "body": {"type": "string"}},
    "required": ["subject", "body"],
    "additionalProperties": False,
}


class SinCandado(RuntimeError):
    """El paso padre no salió todavía. No se genera."""


# --------------------------------------------------------------------------
# Búsqueda de la cola
# --------------------------------------------------------------------------

def cola_de_redaccion(icp: str, days_ahead: int) -> list[dict]:
    """Tareas de Correo en draft, sin Asunto, con la fecha encima.

    Se excluyen las de prioridad low: son las descartadas y las que Claude marcó
    SKIP en una corrida anterior. Sin esa exclusión, cada corrida las volvería a
    intentar para siempre.
    """
    limite = date.today() + timedelta(days=days_ahead + 1)
    tareas = cu.find_tasks(cu.lists_for_icp(icp)["secuencia"],
                           statuses=["draft"], due_before=limite)
    cola = []
    for t in tareas:
        if "· Correo ·" not in t.get("name", ""):
            continue
        if cu.prioridad_de(t) == "low":
            continue
        if cu.get_field(t, "Asunto :"):
            continue
        cola.append(t)
    cola.sort(key=lambda t: int(t.get("due_date") or 0))
    log.info("cola · %d tareas de Correo por redactar", len(cola))
    return cola


def _indice(tareas: list[dict], campo: str) -> dict[str, dict]:
    indice: dict[str, dict] = {}
    for t in tareas:
        if valor := cu.get_field(t, campo):
            indice.setdefault(str(valor).strip().casefold(), t)
    return indice


# --------------------------------------------------------------------------
# Contexto
# --------------------------------------------------------------------------

def contexto_de_tarea(tarea: dict, icp: str, contactos: dict[str, dict],
                      empresas: dict[str, dict], secuencia: list[dict]) -> dict:
    """Arma todo lo que Claude necesita para escribir este correo.

    Levanta SinCandado si el paso es un seguimiento y el padre no se envió.
    """
    partes = cu.parse_task_name(tarea["name"])
    if not partes:
        raise ValueError(f"el nombre no sigue la convención: {tarea['name']!r}")
    paso = partes["paso"]

    # El 'ID :' de la tarea de SECUENCIA es la llave del contacto, tal como vive
    # en CONTACTOS. El nombre parseado es el respaldo.
    clave = str(cu.get_field(tarea, "ID :") or "").strip()
    contacto = contactos.get(clave.casefold())
    if contacto is None:
        alterna = f"{partes['icp']}-{partes['contacto_id']}"
        contacto = contactos.get(alterna.casefold())
    if contacto is None:
        raise ValueError(f"no encontré el contacto con ID : {clave or '<vacío>'}")

    campos_persona, libre_persona = cu.parse_header(
        cu.get_field(contacto, "Contexto de la persona :"))
    perfil = {"urgent": "Decisor", "high": "Champion", "normal": "Validador"}.get(
        cu.prioridad_de(contacto) or "", campos_persona.get("PERFIL", "Validador"))

    nombre_empresa = str(cu.get_field(contacto, "Empresa:") or "").strip()
    empresa = empresas.get(nombre_empresa.casefold())
    campos_empresa, libre_empresa = cu.parse_header(
        cu.get_field(empresa, "Contexto de Empresa :") if empresa else None)

    # Candado de la sección 10.
    hilo_previo: list[dict] = []
    if paso in PADRE:
        marca_padre = f"{partes['icp']}-{partes['contacto_id']}-P{PADRE[paso]:02d}"
        padre = next((t for t in secuencia
                      if cu.get_field(t, "ID de correo :") == marca_padre), None)
        if padre is None:
            raise SinCandado(f"no existe la tarea padre P{PADRE[paso]:02d}")
        if not cu.get_field(padre, "Gmail thread ID :"):
            raise SinCandado(f"el paso padre P{PADRE[paso]:02d} no tiene "
                             f"Gmail thread ID, o sea que nunca se envió")
        # El hilo previo entra al prompt para que el seguimiento sea un bump
        # real y no repita lo ya dicho.
        for t in sorted(secuencia, key=lambda x: x.get("name", "")):
            p = cu.parse_task_name(t.get("name", ""))
            if (p and p["contacto_id"] == partes["contacto_id"]
                    and p["paso"] in HILO and HILO[p["paso"]] == HILO[paso]
                    and p["paso"] < paso and cu.get_field(t, "Asunto :")):
                hilo_previo.append({
                    "paso": p["paso"],
                    "asunto": cu.get_field(t, "Asunto :"),
                    "cuerpo": cu.get_field(t, "Cuerpo del correo :"),
                })

    return {
        "paso": paso,
        "icp": icp,
        "hilo": HILO.get(paso, "A"),
        "es_seguimiento": paso in PADRE,
        "contacto": {
            "nombre": partes["nombre"],
            "perfil": perfil,
            "correo": cu.get_field(contacto, "Correo"),
            "linkedin": cu.get_field(contacto, "Linkedin"),
            "senal": campos_persona.get("SENAL"),
            "fuente": campos_persona.get("FUENTE"),
            "contexto": libre_persona,
        },
        "empresa": {
            "nombre": nombre_empresa,
            "senal": campos_empresa.get("SENAL"),
            "plataforma": campos_empresa.get("PLATAFORMA"),
            "devs_internos": campos_empresa.get("DEVS_INTERNOS"),
            "radar": campos_empresa.get("RADAR"),
            "contexto": libre_empresa,
        },
        "hilo_previo": hilo_previo,
    }


def instruccion_de_paso(ctx: dict, objetivo: str) -> str:
    """El mensaje de usuario: objetivo del paso, contexto y el hilo previo."""
    lineas = [
        f"Paso {ctx['paso']} de la cadencia, hilo {ctx['hilo']}. ICP {ctx['icp'].upper()}.",
        f"Objetivo de este correo: {objetivo}",
        "",
    ]
    if ctx["es_seguimiento"]:
        lineas += [
            "ESTE ES UN SEGUIMIENTO DENTRO DE UN HILO YA ABIERTO.",
            "No es un correo nuevo. No te presentes de nuevo, no repitas la "
            "propuesta de valor completa y no vuelvas a explicar quién es U3 TECH.",
            "Dos o tres oraciones. Retomá lo ya dicho y agregá una sola cosa nueva.",
            "El asunto tiene que ser el mismo del correo padre, sin 'Re:', que lo "
            "agrega el cliente de correo.",
            "",
            "Lo que ya se le escribió en este hilo:",
            json.dumps(ctx["hilo_previo"], ensure_ascii=False, indent=2),
            "",
        ]
    lineas += [
        "Contacto:", json.dumps(ctx["contacto"], ensure_ascii=False, indent=2), "",
        "Empresa:", json.dumps(ctx["empresa"], ensure_ascii=False, indent=2), "",
        "Devolvé subject y body. Si no hay nada concreto y verificable que decir "
        'sobre esta empresa o esta persona, devolvé subject "SKIP" y body vacío. '
        "No inventes.",
    ]
    return "\n".join(lineas)


# --------------------------------------------------------------------------
# Claude
# --------------------------------------------------------------------------

def redactar(ctx: dict, objetivo: str) -> dict[str, str]:
    import anthropic
    cliente = anthropic.Anthropic()
    resp = cliente.messages.create(
        model=MODELO,
        max_tokens=4000,
        thinking={"type": "adaptive"},
        system=[{"type": "text", "text": SYSTEM_PROMPT,
                 "cache_control": {"type": "ephemeral"}}],
        output_config={"format": {"type": "json_schema", "schema": ESQUEMA}},
        messages=[{"role": "user", "content": instruccion_de_paso(ctx, objetivo)}],
    )
    texto = next(b.text for b in resp.content if b.type == "text")
    return json.loads(texto)


# --------------------------------------------------------------------------
# Corrida
# --------------------------------------------------------------------------

def objetivos_de_cadencia() -> dict[int, str]:
    from enroll_sequence import CADENCIA
    return {paso: objetivo for paso, _, _, objetivo in CADENCIA}


def correr(icp: str, days_ahead: int, limite: int | None, dry_run: bool) -> int:
    listas = cu.lists_for_icp(icp)
    cola = cola_de_redaccion(icp, days_ahead)
    if not cola:
        print(f"No hay correos por redactar en el ICP {icp.upper()}.")
        return 0
    if limite:
        cola = cola[:limite]

    secuencia = cu.find_tasks(listas["secuencia"], include_closed=True)
    contactos = _indice(cu.find_tasks(listas["contactos"], include_closed=True), "ID :")
    empresas = _indice(cu.find_tasks(listas["empresas"], include_closed=True), "Empresa:")
    objetivos = objetivos_de_cadencia()

    print(f"\n{'=' * 74}")
    print(f"{'DRY RUN · ' if dry_run else ''}Redacción · ICP {icp.upper()} · "
          f"{len(cola)} correo(s) · modelo {MODELO}")
    print(f"{'=' * 74}")
    if dry_run:
        print("No se llama a Claude ni se escribe en ClickUp.\n")

    escritos = saltados = frenados = errores = 0

    for tarea in cola:
        etiqueta = tarea.get("name", tarea["id"])
        try:
            ctx = contexto_de_tarea(tarea, icp, contactos, empresas, secuencia)
        except SinCandado as exc:
            frenados += 1
            log.warning("CANDADO · %s · %s", etiqueta, exc)
            print(f"  CANDADO   {etiqueta}\n            {exc}")
            continue
        except (ValueError, cu.ClickUpError) as exc:
            errores += 1
            log.error("%s · %s", etiqueta, exc)
            print(f"  ERROR     {etiqueta}: {exc}")
            continue

        if dry_run:
            print(f"\n  redactaría {etiqueta}")
            print(f"    hilo {ctx['hilo']} · "
                  f"{'seguimiento de P%02d' % PADRE[ctx['paso']] if ctx['es_seguimiento'] else 'correo nuevo'}"
                  f" · perfil {ctx['contacto']['perfil']}")
            print(f"    empresa: SENAL={ctx['empresa']['senal']!r} "
                  f"PLATAFORMA={ctx['empresa']['plataforma']!r} "
                  f"RADAR={ctx['empresa']['radar']!r}")
            if ctx["hilo_previo"]:
                print(f"    hilo previo: {len(ctx['hilo_previo'])} correo(s) ya escrito(s)")
            escritos += 1
            continue

        try:
            salida = redactar(ctx, objetivos.get(ctx["paso"], ""))
        except Exception as exc:                 # un fallo no frena el lote
            errores += 1
            log.error("Claude falló en %s: %s", etiqueta, exc)
            print(f"  ERROR     {etiqueta}: {exc}")
            continue

        asunto = (salida.get("subject") or "").strip()
        if asunto.upper() == "SKIP":
            try:
                cu.update_task(tarea["id"], priority="low")
                saltados += 1
                print(f"  SKIP      {etiqueta}  (prioridad low, no hay nada concreto)")
            except cu.ClickUpError as exc:
                errores += 1
                log.error("no pude marcar SKIP en %s: %s", etiqueta, exc)
            continue

        try:
            cu.update_task(tarea["id"], custom_fields={
                "Asunto :": asunto,
                "Cuerpo del correo :": salida.get("body", ""),
            })
            escritos += 1
            palabras = len((salida.get("body") or "").split())
            print(f"  escrito   {etiqueta}\n            {asunto}  ({palabras} palabras)")
        except cu.ClickUpError as exc:
            errores += 1
            log.error("no pude escribir %s: %s", etiqueta, exc)

    print(f"\n{'-' * 74}")
    print(f"Correos redactados  : {escritos}{'  (simulados)' if dry_run else ''}")
    print(f"SKIP de Claude      : {saltados}")
    print(f"Frenados por candado: {frenados}")
    print(f"Errores             : {errores}")
    if frenados:
        print("\nLos frenados esperan a que el correo padre salga y quede su "
              "Gmail thread ID.\nNo es un error: es el candado haciendo su trabajo.")
    if escritos and not dry_run:
        print("\nQuedaron en draft sin prioridad. Revisalos desde Cowork:\n"
              "  aprobar -> prioridad urgent    descartar -> prioridad low")
    return 1 if errores else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Redacta con Claude los correos pendientes de la cadencia.")
    # El cron de la sección 8 invoca este script sin --icp, así que no puede
    # ser obligatorio. Sin bandera, redacta los dos ICP.
    parser.add_argument("--icp", choices=["a", "b", "ambos"], default="ambos")
    parser.add_argument("--days-ahead", type=int, default=DEFAULT_DAYS_AHEAD,
                        dest="days_ahead",
                        help=f"ventana de vencimiento (default {DEFAULT_DAYS_AHEAD})")
    parser.add_argument("--limit", type=int, default=None,
                        help="tope de correos a redactar en esta corrida")
    parser.add_argument("--dry-run", action="store_true",
                        help="muestra qué redactaría sin llamar a Claude "
                             "ni escribir en ClickUp")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)-7s %(message)s")

    if not args.dry_run and not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        print("Falta ANTHROPIC_API_KEY. Sin ella no se puede redactar.",
              file=sys.stderr)
        return 1

    icps = ["a", "b"] if args.icp == "ambos" else [args.icp]
    try:
        codigos = [correr(icp, args.days_ahead, args.limit, args.dry_run)
                   for icp in icps]
    except cu.ClickUpError as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1
    return max(codigos) if codigos else 0


if __name__ == "__main__":
    raise SystemExit(main())
