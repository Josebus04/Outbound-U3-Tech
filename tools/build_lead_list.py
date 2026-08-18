#!/usr/bin/env python3
"""Construcción de listas de prospección: Apollo -> ClickUp.

Dos fases separadas por un punto de control humano (sección 3 del workflow):

  --phase empresas   busca organizaciones, las crea en EMPRESAS sin prioridad.
                     Jose entra al dominio de cada una y confirma que tiene
                     plataforma propia en producción. Aprobadas -> urgent.

  --phase contactos  lee las aprobadas, baja contactos y los crea en CONTACTOS.

Regla de oro: Claude decide el contenido, el script decide las fechas.
Los créditos de Apollo son escasos: se filtra antes de enriquecer, siempre.

Referencia: workflows/outbound_u3tech_v2.md, secciones 3 y 5 (prompt 4).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
import unicodedata
from datetime import date
from typing import Any, Iterable

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import clickup_helper as cu

log = logging.getLogger("leads")

# --------------------------------------------------------------------------
# Definición de ICP — sección 3 del workflow
# --------------------------------------------------------------------------

CENTROAMERICA = ["Guatemala", "El Salvador", "Honduras", "Nicaragua",
                 "Costa Rica", "Panama", "Belize"]

ICP_A = {
    "organization_num_employees_ranges": ["1,10", "11,20"],
    "person_titles": ["Founder", "Co-Founder", "CEO", "Fundador",
                      "Cofundador", "Director General", "Gerente General"],
    "person_locations": CENTROAMERICA,
    "organization_founded_year_min": 2022,
}

ICP_B = {
    "organization_num_employees_ranges": ["51,100", "101,200", "201,500"],
    "person_titles": ["CTO", "CISO", "Chief Technology Officer",
                      "Director de Tecnologia", "Director de TI",
                      "Gerente de TI", "Director de Operaciones",
                      "Gerente de Producto", "Head of Engineering",
                      "Director General", "Gerente General"],
    "person_locations": CENTROAMERICA,
}

ICP = {"a": ICP_A, "b": ICP_B}

# Sección 3.4. Ya recibieron campañas previas de Apollo.
LISTA_NEGRA = ["Motoshop VRC", "Grupo CLC", "Envía de Guatemala",
               "Matus International"]
LISTA_CLIENTES_UDH = cu.CONFIG["listas_externas"]["clientes_udh"]["list_id"]

# Perfil del contacto -> prioridad nativa (sección 2.3).
#
# SUPUESTO: el workflow define los tres perfiles y su prioridad, pero no dice
# qué cargo cae en cuál. Esta tabla es una lectura de la sección 6 —el decisor
# carga el costo de no actuar, el champion hace circular el documento hacia
# arriba, el validador cuida la operación de su equipo— cruzada con la nota de
# la sección 3.3 de que en empresas chicas manda el Gerente General.
# Es lo único acá que no sale literal del workflow. Ajustable de una línea.
PERFILES: dict[str, list[str]] = {
    "decisor": ["chief executive", "ceo", "founder", "co-founder", "cofounder",
                "fundador", "cofundador", "director general", "gerente general",
                "propietario", "owner", "presidente",
                "chief technology officer", "cto", "ciso",
                "director de tecnologia", "director de tecnología"],
    "champion": ["head of engineering", "vp of engineering",
                 "gerente de producto", "product manager", "director de ti",
                 "director de sistemas", "director de operaciones",
                 "chief operating officer", "coo"],
    "validador": ["gerente de ti", "gerente de sistemas", "jefe de sistemas",
                  "jefe de ti", "coordinador", "encargado", "analista",
                  "supervisor"],
}
PRIORIDAD_DE_PERFIL = {"decisor": "urgent", "champion": "high",
                       "validador": "normal"}

# Plataformas cerradas: proxy del descalificador "solo sitio informativo o
# ecommerce en plataforma cerrada" del ICP B.
PLATAFORMAS_CERRADAS = {"shopify", "wix", "squarespace", "wordpress.com",
                        "godaddy website builder", "weebly", "jimdo",
                        "bigcommerce", "woocommerce"}

MAX_SIN_CONFIRMAR = 25          # arriba de esto hay que escribir CONFIRMO

APOLLO = "https://api.apollo.io/api/v1"
MODELO_CLAUDE = "claude-opus-5"


class ApolloError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# Capa Apollo
# --------------------------------------------------------------------------

def _apollo(metodo: str, ruta: str, **kwargs: Any) -> dict:
    """Llama a Apollo. La llave va en el header X-Api-Key.

    En query string o en el body devuelve 422 (sección 10 del workflow).
    """
    key = os.environ.get("APOLLO_API_KEY", "").strip()
    if not key:
        raise ApolloError("Falta APOLLO_API_KEY.")
    cabeceras = {"X-Api-Key": key, "Content-Type": "application/json"}

    for intento in range(1, 4):
        resp = requests.request(metodo, f"{APOLLO}{ruta}", headers=cabeceras,
                                timeout=45, **kwargs)
        if resp.status_code == 429 or resp.status_code >= 500:
            if intento == 3:
                raise ApolloError(f"{ruta} -> HTTP {resp.status_code} tras 3 intentos")
            espera = int(resp.headers.get("Retry-After") or 10 * 2 ** (intento - 1))
            log.warning("Apollo %s -> %s, reintento %d/3 en %ds",
                        ruta, resp.status_code, intento, espera)
            time.sleep(espera)
            continue
        if not resp.ok:
            raise ApolloError(f"{ruta} -> HTTP {resp.status_code}: {resp.text[:300]}")
        datos = resp.json()
        if isinstance(datos, dict) and datos.get("error"):
            raise ApolloError(f"{ruta} -> {datos['error']}")
        return datos
    raise ApolloError(f"{ruta} agotó los reintentos")


def buscar_organizaciones(icp: str, objetivo: int) -> list[dict]:
    """Busca organizaciones del ICP. No gasta créditos.

    La respuesta es delgada: trae nombre, dominio, año de fundación y
    crecimiento de headcount, pero no industria, empleados ni descripción.
    Eso llega recién al enriquecer.
    """
    filtros = ICP[icp]
    cuerpo = {
        "organization_locations": filtros["person_locations"],
        "organization_num_employees_ranges": filtros["organization_num_employees_ranges"],
        "per_page": 100,
    }
    encontradas: list[dict] = []
    pagina = 1
    while len(encontradas) < objetivo and pagina <= 10:
        datos = _apollo("POST", "/mixed_companies/search",
                        json={**cuerpo, "page": pagina})
        lote = datos.get("organizations") or []
        if not lote:
            break
        encontradas.extend(lote)
        total = (datos.get("pagination") or {}).get("total_pages", pagina)
        if pagina >= total:
            break
        pagina += 1
    log.info("Apollo · %d organizaciones candidatas en %d página(s)",
             len(encontradas), pagina)
    return encontradas


def enriquecer_organizacion(dominio: str) -> dict | None:
    """GASTA 1 CRÉDITO. Trae industria, empleados, país, descripción, tecnologías."""
    datos = _apollo("GET", "/organizations/enrich", params={"domain": dominio})
    return datos.get("organization")


def buscar_personas(dominio: str, titulos: list[str], tope: int) -> list[dict]:
    """Busca contactos de una empresa. No gasta créditos.

    Devuelve un preview: nombre de pila, apellido ofuscado, título y la bandera
    has_email. El correo, el nombre completo y el LinkedIn llegan al enriquecer.
    El filtro de contact_email_status va acá, ANTES de gastar un solo crédito.
    """
    datos = _apollo("POST", "/mixed_people/api_search", json={
        "q_organization_domains_list": [dominio],
        "person_titles": titulos,
        "contact_email_status": ["verified", "likely_to_engage"],
        "per_page": max(tope * 4, 10),
        "page": 1,
    })
    return datos.get("people") or []


def enriquecer_persona(apollo_id: str) -> dict | None:
    """GASTA 1 CRÉDITO. Trae nombre completo, correo, LinkedIn y la organización."""
    datos = _apollo("POST", "/people/match", json={
        "id": apollo_id,
        "reveal_personal_emails": False,
        "reveal_phone_number": False,
    })
    return datos.get("person")


# --------------------------------------------------------------------------
# Deduplicación
# --------------------------------------------------------------------------

def _normalizar(texto: str | None) -> str:
    """Minúsculas, sin acentos, sin puntuación ni formas societarias."""
    if not texto:
        return ""
    t = unicodedata.normalize("NFKD", str(texto))
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    t = re.sub(r"\b(s\.?a\.?(\s*de\s*c\.?v\.?)?|sociedad anonima|ltda?|inc|llc|corp|"
               r"group|grupo|company|cia)\b", " ", t)
    return re.sub(r"[^a-z0-9]+", "", t)


def _normalizar_dominio(valor: str | None) -> str:
    if not valor:
        return ""
    d = str(valor).strip().casefold()
    d = re.sub(r"^https?://", "", d).split("/")[0]
    return d[4:] if d.startswith("www.") else d


def cargar_exclusiones(icp: str) -> tuple[set[str], set[str]]:
    """Nombres y dominios que no deben entrar. Lee ClickUp, no gasta créditos.

    Cruza tres fuentes: la lista negra de la sección 3.4, la lista Clientes UDH
    y lo que ya existe en EMPRESAS del ICP.
    """
    nombres = {_normalizar(n) for n in LISTA_NEGRA}
    dominios: set[str] = set()

    for tarea in cu.find_tasks(LISTA_CLIENTES_UDH, include_closed=True):
        nombres.add(_normalizar(tarea.get("name")))
        nombres.add(_normalizar(cu.get_field(tarea, "Empresa:")))
        dominios.add(_normalizar_dominio(cu.get_field(tarea, "DOMINIO :")))

    for tarea in cu.find_tasks(cu.lists_for_icp(icp)["empresas"], include_closed=True):
        nombres.add(_normalizar(tarea.get("name")))
        dominios.add(_normalizar_dominio(cu.get_field(tarea, "DOMINIO :")))

    nombres.discard("")
    dominios.discard("")
    log.info("exclusiones · %d nombres · %d dominios", len(nombres), len(dominios))
    return nombres, dominios


def apollo_ids_existentes(list_id: str) -> set[str]:
    ids = {cu.get_field(t, "Apollo ID :") for t in
           cu.find_tasks(list_id, include_closed=True)}
    ids.discard(None)
    return {str(i) for i in ids}


def siguiente_correlativo(list_id: str, icp: str) -> int:
    """Lee el mayor {ICP}-NNNN existente y devuelve el siguiente."""
    patron = re.compile(rf"^{icp.upper()}-(\d+)$", re.I)
    mayor = 0
    for tarea in cu.find_tasks(list_id, include_closed=True):
        m = patron.match(str(cu.get_field(tarea, "ID :") or "").strip())
        if m:
            mayor = max(mayor, int(m.group(1)))
    return mayor + 1


# --------------------------------------------------------------------------
# Descalificadores — sección 3.2 y 3.3
# --------------------------------------------------------------------------

def descalificar(icp: str, org: dict) -> str | None:
    """Devuelve el motivo si la empresa está descalificada, o None.

    Solo codifica lo que Apollo permite verificar. Los descalificadores que
    dependen del ojo humano —cofundador técnico a tiempo completo en el ICP A,
    más de 10 desarrolladores internos en el ICP B— quedan para la revisión
    manual y por eso DEVS_INTERNOS nace en 'pendiente'.
    """
    empleados = org.get("estimated_num_employees")
    pais = (org.get("country") or "").strip()
    tecnologias = {str(t).casefold() for t in (org.get("technology_names") or [])}

    if not org.get("primary_domain"):
        return "sin dominio verificable en Apollo"

    if icp == "a":
        if empleados and empleados > 25:
            return f"mas de 25 empleados ({empleados})"
        fundada = org.get("founded_year")
        if fundada and fundada < ICP_A["organization_founded_year_min"]:
            return f"fundada en {fundada}, antes de 2022"
    else:
        if pais and pais not in CENTROAMERICA:
            return f"sede fuera de Centroamerica ({pais})"
        cerradas = tecnologias & PLATAFORMAS_CERRADAS
        if cerradas:
            return f"sitio en plataforma cerrada ({', '.join(sorted(cerradas))})"
    return None


def _sin_acentos(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in t if not unicodedata.combining(c)).casefold()


# Cotejo por palabra completa, no por subcadena. Sin los límites de palabra,
# "cto" matchea dentro de "director" y de "producto", y un Gerente de Producto
# entra como Decisor con prioridad urgent.
_PERFILES_RE: dict[str, list[re.Pattern]] = {
    perfil: [re.compile(rf"(?<!\w){re.escape(_sin_acentos(c))}(?!\w)")
             for c in claves]
    for perfil, claves in PERFILES.items()
}


def perfil_de_titulo(titulo: str | None) -> str:
    """Cargo -> perfil. Ver la nota de PERFILES: es un supuesto, no el workflow."""
    t = _sin_acentos(titulo or "")
    for perfil in ("decisor", "champion", "validador"):
        if any(rx.search(t) for rx in _PERFILES_RE[perfil]):
            return perfil
    return "validador"


def tamano_a_opcion(empleados: int | None) -> str | None:
    """Empleados -> bucket del dropdown de ClickUp, que es más grueso."""
    if not empleados:
        return None
    if empleados <= 10:
        return "1 - 10"
    if empleados <= 50:
        return "10 - 50"
    if empleados <= 100:
        return "50 - 100"
    return "+ 100"


# --------------------------------------------------------------------------
# Contexto libre, escrito por Claude
# --------------------------------------------------------------------------

SYSTEM_CONTEXTO = """Escribes el contexto interno de prospección de U3 TECH sobre
una empresa de Guatemala o Centroamérica. Lo lee el equipo comercial, no el prospecto.

A partir de los datos de Apollo que te pasan:

- "senal": en menos de 10 palabras, el indicio más concreto de que esta empresa
  podría necesitar desarrollo de software o ciberseguridad. Si no hay ninguno
  claro en los datos, devuelve "sin senal clara".
- "plataforma": si los datos sugieren que tiene plataforma, portal, app o SaaS
  propio en producción, descríbelo en menos de 12 palabras. Si no hay evidencia,
  devuelve "por verificar en el dominio".
- "contexto": de 2 a 3 oraciones sobre a qué se dedica y qué la hace relevante
  o no para U3 TECH. Español neutro con tuteo, sin voseo.

Reglas: solo lo que esté en los datos. No inventes cifras, clientes, tecnologías
ni planes. Sin guiones largos ni guiones medios; los rangos se escriben "2 a 4".
Si los datos son pobres, dilo en vez de rellenar."""

ESQUEMA_CONTEXTO = {
    "type": "object",
    "properties": {"senal": {"type": "string"},
                   "plataforma": {"type": "string"},
                   "contexto": {"type": "string"}},
    "required": ["senal", "plataforma", "contexto"],
    "additionalProperties": False,
}


def generar_contexto(org: dict) -> dict[str, str]:
    """Claude redacta señal, plataforma y contexto libre a partir de Apollo.

    Si no hay ANTHROPIC_API_KEY, cae a la descripción cruda de Apollo y lo deja
    dicho en el log. Preferimos un contexto pobre y honesto a frenar la corrida.
    """
    respaldo = {
        "senal": "pendiente",
        "plataforma": "por verificar en el dominio",
        "contexto": (org.get("short_description") or "Sin descripción en Apollo.")[:600],
    }
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        log.warning("sin ANTHROPIC_API_KEY · %s usa la descripción cruda de Apollo",
                    org.get("name"))
        return respaldo
    try:
        import anthropic
    except ImportError:
        log.warning("falta el paquete anthropic · %s usa la descripción cruda",
                    org.get("name"))
        return respaldo

    datos = {k: org.get(k) for k in
             ("name", "primary_domain", "industry", "estimated_num_employees",
              "founded_year", "country", "city", "short_description")}
    datos["technology_names"] = (org.get("technology_names") or [])[:25]
    datos["keywords"] = (org.get("keywords") or [])[:25]

    try:
        cliente = anthropic.Anthropic()
        resp = cliente.messages.create(
            model=MODELO_CLAUDE,
            max_tokens=1500,
            system=SYSTEM_CONTEXTO,
            output_config={"format": {"type": "json_schema",
                                      "schema": ESQUEMA_CONTEXTO}},
            messages=[{"role": "user",
                       "content": json.dumps(datos, ensure_ascii=False)}],
        )
        texto = next(b.text for b in resp.content if b.type == "text")
        return json.loads(texto)
    except Exception as exc:                      # una empresa no frena el lote
        log.warning("Claude falló para %s (%s), uso la descripción cruda",
                    org.get("name"), exc)
        return respaldo


# --------------------------------------------------------------------------
# Fase empresas
# --------------------------------------------------------------------------

def fase_empresas(icp: str, limite: int, dry_run: bool) -> None:
    lista = cu.lists_for_icp(icp)["empresas"]
    hoy = date.today().isoformat()

    if dry_run:
        _plan_empresas(icp, limite, lista, hoy)
        return

    nombres_excluidos, dominios_excluidos = cargar_exclusiones(icp)
    ya_estan = apollo_ids_existentes(lista)
    correlativo = siguiente_correlativo(lista, icp)

    candidatas = buscar_organizaciones(icp, objetivo=limite * 4)

    # Filtro barato ANTES de gastar créditos.
    filtradas: list[dict] = []
    descartes = {"duplicada": 0, "lista negra": 0, "sin dominio": 0}
    for org in candidatas:
        dominio = _normalizar_dominio(org.get("primary_domain") or org.get("website_url"))
        if not dominio:
            descartes["sin dominio"] += 1
            continue
        if str(org.get("id")) in ya_estan or dominio in dominios_excluidos:
            descartes["duplicada"] += 1
            continue
        if _normalizar(org.get("name")) in nombres_excluidos:
            descartes["lista negra"] += 1
            continue
        org["_dominio"] = dominio
        filtradas.append(org)
        if len(filtradas) >= limite:
            break

    log.info("filtro previo · %d candidatas -> %d a enriquecer · descartes %s",
             len(candidatas), len(filtradas), descartes)
    if not filtradas:
        print("Nada que crear. Todas las candidatas ya existen o están excluidas.")
        return

    creadas = rechazadas = errores = 0
    for org in filtradas:
        try:
            completa = enriquecer_organizacion(org["_dominio"])      # 1 crédito
            if not completa:
                log.warning("Apollo no enriqueció %s", org.get("name"))
                errores += 1
                continue
            completa.setdefault("id", org.get("id"))

            motivo = descalificar(icp, completa)
            ctx = generar_contexto(completa)

            cabecera = {
                "SENAL": ctx["senal"],
                "PLATAFORMA": ctx["plataforma"],
                "DEVS_INTERNOS": "pendiente",
                "CICLO": hoy,
            }
            if motivo:
                cabecera["MOTIVO"] = motivo

            campos = {
                "ID :": f"{icp.upper()}-{correlativo:04d}",
                "Empresa:": completa.get("name"),
                "Apollo ID :": str(completa.get("id") or ""),
                "DOMINIO :": f"https://{org['_dominio']}",
                "Industria": completa.get("industry"),
                "Pais": completa.get("country"),
                "Tamaño (colaboradores) :": tamano_a_opcion(
                    completa.get("estimated_num_employees")),
                "Contexto de Empresa :": cu.build_header(cabecera, ctx["contexto"]),
            }
            campos = {k: v for k, v in campos.items() if v not in (None, "")}

            cu.create_task(
                list_id=lista,
                name=completa.get("name"),
                status="rechazado" if motivo else "por ser contactado",
                priority=None,
                custom_fields=campos,
            )
            correlativo += 1
            if motivo:
                rechazadas += 1
                print(f"  RECHAZADA  {completa.get('name')} — {motivo}")
            else:
                creadas += 1
                print(f"  creada     {completa.get('name')} · "
                      f"{completa.get('industry')} · "
                      f"{completa.get('estimated_num_employees')} empleados")
        except (ApolloError, cu.ClickUpError) as exc:
            errores += 1
            log.error("falló %s: %s", org.get("name"), exc)

    print(f"\nEmpresas creadas para revisión: {creadas}")
    print(f"Creadas ya rechazadas: {rechazadas}")
    print(f"Errores: {errores}")
    print(f"Créditos de Apollo gastados: {creadas + rechazadas + errores}")
    print("\nSiguiente paso, y no se automatiza: entrá al dominio de cada empresa "
          "y confirmá que tiene plataforma propia en producción.\n"
          "  Aprobada -> prioridad Urgent.   Descartada -> status rechazado.")


# --------------------------------------------------------------------------
# Fase contactos
# --------------------------------------------------------------------------

def fase_contactos(icp: str, limite: int, por_empresa: int, dry_run: bool) -> None:
    listas = cu.lists_for_icp(icp)
    hoy = date.today().isoformat()

    if dry_run:
        _plan_contactos(icp, limite, por_empresa, listas, hoy)
        return

    aprobadas = cu.find_tasks(listas["empresas"],
                              statuses=["por ser contactado"],
                              priorities=["urgent"])
    if not aprobadas:
        print("No hay empresas aprobadas. Revisá EMPRESAS y poné prioridad "
              "Urgent a las que tengan plataforma propia en producción.")
        return

    ya_estan = apollo_ids_existentes(listas["contactos"])
    correlativo = siguiente_correlativo(listas["contactos"], icp)
    titulos = ICP[icp]["person_titles"]

    print(f"{len(aprobadas)} empresa(s) aprobada(s). Tope {limite} contactos, "
          f"{por_empresa} por empresa.\n")

    creados = errores = 0
    for empresa in aprobadas:
        if creados >= limite:
            break
        nombre_empresa = cu.get_field(empresa, "Empresa:") or empresa["name"]
        dominio = _normalizar_dominio(cu.get_field(empresa, "DOMINIO :"))
        if not dominio:
            log.warning("%s no tiene DOMINIO, se salta", nombre_empresa)
            continue

        try:
            preview = buscar_personas(dominio, titulos, por_empresa)
        except ApolloError as exc:
            log.error("búsqueda falló para %s: %s", nombre_empresa, exc)
            errores += 1
            continue

        # Filtro ANTES de enriquecer: correo disponible y no duplicado.
        elegibles = [p for p in preview
                     if p.get("has_email") and str(p.get("id")) not in ya_estan]
        elegibles = elegibles[:min(por_empresa, limite - creados)]
        log.info("%s · %d en preview -> %d a enriquecer",
                 nombre_empresa, len(preview), len(elegibles))

        for prev in elegibles:
            try:
                persona = enriquecer_persona(str(prev["id"]))          # 1 crédito
                if not persona or not persona.get("email"):
                    log.warning("sin correo tras enriquecer: %s", prev.get("id"))
                    errores += 1
                    continue

                perfil = perfil_de_titulo(persona.get("title"))
                telefonos = persona.get("phone_numbers") or []
                telefono = telefonos[0].get("raw_number") if telefonos else None

                cabecera = {"PERFIL": perfil.capitalize(), "FUENTE": "Apollo",
                            "SENAL": f"{persona.get('title') or 'sin cargo'} en {nombre_empresa}"}
                cuerpo = (f"Contacto bajado el {hoy}. Correo {persona.get('email_status')}."
                          f" Cargo: {persona.get('title')}.")

                campos = {
                    "ID :": f"{icp.upper()}-{correlativo:04d}",
                    "Empresa:": nombre_empresa,
                    "Apollo ID :": str(persona.get("id") or ""),
                    "Correo": persona.get("email"),
                    "Telefono": telefono,
                    "Linkedin": persona.get("linkedin_url"),
                    "Contexto de la persona :": cu.build_header(cabecera, cuerpo),
                }
                campos = {k: v for k, v in campos.items() if v not in (None, "")}

                cu.create_task(
                    list_id=listas["contactos"],
                    name=f"{nombre_empresa} · {persona.get('name')}",
                    status="nuevo",
                    priority=PRIORIDAD_DE_PERFIL[perfil],
                    custom_fields=campos,
                )
                ya_estan.add(str(persona.get("id")))
                correlativo += 1
                creados += 1
                print(f"  {nombre_empresa} · {persona.get('name')} — "
                      f"{perfil} ({PRIORIDAD_DE_PERFIL[perfil]})")
            except (ApolloError, cu.ClickUpError) as exc:
                errores += 1
                log.error("falló contacto de %s: %s", nombre_empresa, exc)

        cu.update_task(empresa["id"], status="en secuencia")

    print(f"\nContactos creados: {creados}")
    print(f"Errores: {errores}")
    print(f"Créditos de Apollo gastados: {creados + errores}")


# --------------------------------------------------------------------------
# Dry run — no toca Apollo ni ClickUp
# --------------------------------------------------------------------------

def _encabezado(titulo: str) -> None:
    print(f"\n{'=' * 74}\n{titulo}\n{'=' * 74}")


def _plan_empresas(icp: str, limite: int, lista: str, hoy: str) -> None:
    filtros = ICP[icp]
    _encabezado(f"DRY RUN · fase empresas · ICP {icp.upper()} · limite {limite}")
    print("No se llama a Apollo ni a ClickUp. Esto es lo que haría.\n")

    print("1. Buscaría en Apollo  POST /mixed_companies/search")
    print("   header: X-Api-Key")
    print("   " + json.dumps({
        "organization_locations": filtros["person_locations"],
        "organization_num_employees_ranges": filtros["organization_num_employees_ranges"],
        "per_page": 100, "page": "1..n"}, ensure_ascii=False, indent=3)[1:-1].strip())

    print("\n2. Descartaría antes de gastar un crédito, cruzando contra:")
    print(f"   · lista negra de la sección 3.4: {', '.join(LISTA_NEGRA)}")
    print(f"   · lista Clientes UDH ({LISTA_CLIENTES_UDH}), por nombre y dominio")
    print(f"   · EMPRESAS del ICP {icp.upper()} ({lista}), por Apollo ID y dominio")
    print("   · candidatas sin dominio")

    print(f"\n3. Enriquecería las primeras {limite} sobrevivientes")
    print(f"   GET /organizations/enrich?domain=...   GASTA 1 CRÉDITO CADA UNA")
    print(f"   Costo máximo de esta corrida: {limite} créditos de Apollo")

    print(f"\n4. Descalificadores del ICP {icp.upper()} que sí puedo verificar:")
    if icp == "a":
        print("   · más de 25 empleados")
        print("   · fundada antes de 2022")
    else:
        print(f"   · país fuera de {', '.join(CENTROAMERICA)}")
        print(f"   · sitio en plataforma cerrada: {', '.join(sorted(PLATAFORMAS_CERRADAS))}")
    print("   · sin dominio verificable")
    print("   Se crean igual, con status 'rechazado' y MOTIVO en la cabecera.")
    print("   NO verificables por API, quedan para tu revisión: "
          + ("cofundador técnico a tiempo completo." if icp == "a"
             else "más de 10 desarrolladores internos, plataforma propia real."))

    print(f"\n5. Crearía en EMPRESAS {lista}, una tarea por empresa:")
    print("   nombre    = el nombre de la empresa")
    print("   status    = 'por ser contactado'   (o 'rechazado' si descalifica)")
    print("   prioridad = ninguna, la ponés vos al aprobar")
    for campo, origen in [
            ("ID :", f"{icp.upper()}-NNNN, correlativo siguiente al mayor existente"),
            ("Empresa:", "organization.name"),
            ("Apollo ID :", "organization.id"),
            ("DOMINIO :", "https:// + primary_domain"),
            ("Industria", "organization.industry"),
            ("Pais", "organization.country"),
            ("Tamaño (colaboradores) :", "empleados -> bucket, por UUID de opción"),
            ("Contexto de Empresa :", "cabecera + contexto libre de Claude")]:
        print(f"   {campo:26} <- {origen}")

    print(f"\n   Cabecera de Contexto de Empresa:")
    print("   " + cu.build_header(
        {"SENAL": "<Claude>", "PLATAFORMA": "<Claude>",
         "DEVS_INTERNOS": "pendiente", "CICLO": hoy},
        "<contexto libre que redacta Claude a partir de la descripción de Apollo>"
    ).replace("\n", "\n   "))

    _aviso_claude()
    print(f"\nPara ejecutarlo de verdad, quitá --dry-run.")


def _plan_contactos(icp: str, limite: int, por_empresa: int,
                    listas: dict, hoy: str) -> None:
    _encabezado(f"DRY RUN · fase contactos · ICP {icp.upper()} · "
                f"limite {limite} · {por_empresa} por empresa")
    print("No se llama a Apollo ni a ClickUp. Esto es lo que haría.\n")

    print(f"1. Leería EMPRESAS {listas['empresas']}")
    print("   status 'por ser contactado' Y prioridad urgent")
    print("   (eso es exactamente lo que vos aprobaste a mano)")

    print("\n2. Por cada empresa buscaría  POST /mixed_people/api_search")
    print("   " + json.dumps({
        "q_organization_domains_list": ["<dominio de la empresa>"],
        "person_titles": ICP[icp]["person_titles"],
        "contact_email_status": ["verified", "likely_to_engage"]},
        ensure_ascii=False, indent=3)[1:-1].strip())
    print("   Esta búsqueda NO gasta créditos y devuelve solo un preview:")
    print("   nombre de pila, apellido ofuscado, cargo y la bandera has_email.")

    print(f"\n3. Descartaría antes de enriquecer:")
    print("   · los que no tienen has_email")
    print(f"   · los que ya existen en CONTACTOS ({listas['contactos']}) por Apollo ID")
    print(f"   · me quedo con {por_empresa} por empresa, tope global {limite}")

    print(f"\n4. Enriquecería  POST /people/match   GASTA 1 CRÉDITO CADA UNO")
    print(f"   Costo máximo de esta corrida: {limite} créditos de Apollo")
    print("   Recién ahí aparecen nombre completo, correo, LinkedIn.")

    print(f"\n5. Crearía en CONTACTOS {listas['contactos']}:")
    print("   nombre    = '{Empresa} · {Nombre del contacto}'")
    print("   status    = 'nuevo'")
    print("   prioridad = según perfil, leído del cargo:")
    for perfil, prioridad in PRIORIDAD_DE_PERFIL.items():
        print(f"       {perfil:10} -> {prioridad:7} ej: {', '.join(PERFILES[perfil][:4])}")
    for campo, origen in [
            ("ID :", f"{icp.upper()}-NNNN correlativo"),
            ("Empresa:", "el nombre de la empresa padre"),
            ("Apollo ID :", "person.id"),
            ("Correo", "person.email"),
            ("Telefono", "person.phone_numbers[0], suele venir vacío"),
            ("Linkedin", "person.linkedin_url"),
            ("Contexto de la persona :", "cabecera PERFIL / FUENTE / SENAL")]:
        print(f"   {campo:26} <- {origen}")
    print("\n   Cabecera de Contexto de la persona:")
    print("   " + cu.build_header(
        {"PERFIL": "<Decisor|Champion|Validador>", "FUENTE": "Apollo",
         "SENAL": "<cargo> en <empresa>"},
        f"Contacto bajado el {hoy}. Correo verified. Cargo: <cargo>."
    ).replace("\n", "\n   "))

    print("\n6. Al terminar cada empresa: status -> 'en secuencia'.")
    print(f"\nPara ejecutarlo de verdad, quitá --dry-run.")


def _aviso_claude() -> None:
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        print("\n   AVISO: no hay ANTHROPIC_API_KEY. En la corrida real el contexto")
        print(f"   libre saldría de la descripción cruda de Apollo, no de Claude.")
        print(f"   Con la llave cargada usaría {MODELO_CLAUDE}.")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Construcción de listas de prospección, Apollo -> ClickUp.")
    parser.add_argument("--phase", required=True, choices=["empresas", "contactos"])
    parser.add_argument("--icp", required=True, choices=["a", "b"])
    parser.add_argument("--limit", type=int, default=20,
                        help="tope de empresas o contactos a crear (default 20)")
    parser.add_argument("--per-empresa", type=int, default=3, dest="per_empresa",
                        help="contactos por empresa en la fase contactos (default 3)")
    parser.add_argument("--dry-run", action="store_true",
                        help="imprime qué haría sin tocar Apollo ni ClickUp")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)-7s %(message)s")

    if args.limit < 1:
        parser.error("--limit tiene que ser 1 o más")

    # Cada empresa y cada contacto cuesta un crédito de Apollo al enriquecer.
    if not args.dry_run and args.limit > MAX_SIN_CONFIRMAR:
        print(f"--limit {args.limit} supera {MAX_SIN_CONFIRMAR} y cada uno gasta "
              f"un crédito de Apollo.")
        if input("Escribí CONFIRMO para seguir: ").strip() != "CONFIRMO":
            print("Cancelado.")
            return 1

    try:
        if args.phase == "empresas":
            fase_empresas(args.icp, args.limit, args.dry_run)
        else:
            fase_contactos(args.icp, args.limit, args.per_empresa, args.dry_run)
    except (ApolloError, cu.ClickUpError) as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
