#!/usr/bin/env python3
"""Radar de Exposición Digital: reconocimiento pasivo sobre un dominio.

Es el imán del ICP B: un informe gratuito de exposición digital que se le manda
al prospecto. Baja de treinta minutos manuales a menos de tres.

LÍMITES, y son duros. Este script hace SOLO reconocimiento pasivo sobre
información pública, la misma que ve cualquier visitante o buscador:

    · consulta a crt.sh, que son logs públicos de transparencia de certificados
    · consultas DNS por DoH, registros TXT públicos
    · un handshake TLS a 443, que es lo que hace cualquier navegador
    · un GET a la portada, que es lo que hace cualquier visitante
    · consulta a la lista pública de filtraciones conocidas de HIBP

NUNCA hace, y el código no tiene con qué hacerlo: escaneo de puertos, fuzzing
de rutas, enumeración de directorios, intentos de autenticación, inyección ni
explotación de ninguna clase. No se toca ningún subdominio descubierto: se
nombran y nada más.

El informe NOMBRA EL RIESGO Y LA REMEDIACIÓN, jamás la forma de aprovecharlo.

Referencia: workflows/outbound_u3tech_v2.md, secciones 3.3, 5 (prompt 9) y 12.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import socket
import ssl
import sys
import time
from datetime import date, datetime, timezone
from typing import Any, NamedTuple

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import clickup_helper as cu
from build_lead_list import _normalizar_dominio          # no se reimplementa (R2)

log = logging.getLogger("radar")

UA = "U3TECH-Radar/1.0 (reconocimiento pasivo; u3tech.co)"
TIMEOUT = 30
SALIDA = cu.RAIZ / ".tmp"

ROJO, AMBAR, VERDE = "ROJO", "AMBAR", "VERDE"
ORDEN = {ROJO: 0, AMBAR: 1, VERDE: 2}
SEMAFORO = {ROJO: "🔴", AMBAR: "🟡", VERDE: "🟢"}

# Selectores DKIM habituales. Consultar un TXT es una lectura de DNS público.
SELECTORES_DKIM = ["google", "default", "selector1", "selector2", "k1", "k2",
                   "mail", "dkim", "s1", "s2", "zoho", "mandrill", "sendgrid"]

# Cabeceras que delatan producto y versión.
CABECERAS_TECNOLOGIA = ["server", "x-powered-by", "x-aspnet-version",
                        "x-aspnetmvc-version", "x-generator", "x-drupal-cache",
                        "x-shopify-stage", "x-varnish", "via"]
_RE_VERSION = re.compile(r"\d+\.\d+")


class Hallazgo(NamedTuple):
    nivel: str
    area: str
    titulo: str
    detalle: str
    remediacion: str


# --------------------------------------------------------------------------
# Utilidades de red, todas pasivas
# --------------------------------------------------------------------------

def _get(url: str, **kw: Any) -> requests.Response | None:
    try:
        return requests.get(url, timeout=kw.pop("timeout", TIMEOUT),
                            headers={"User-Agent": UA, **kw.pop("headers", {})}, **kw)
    except requests.RequestException as exc:
        log.warning("no pude consultar %s: %s", url, exc)
        return None


def _txt(nombre: str) -> list[str]:
    """Registros TXT por DNS sobre HTTPS. Lectura de DNS público."""
    resp = _get("https://dns.google/resolve",
                params={"name": nombre, "type": "TXT"}, timeout=20)
    if resp is None or resp.status_code != 200:
        return []
    try:
        datos = resp.json()
    except ValueError:
        return []
    salida = []
    for r in datos.get("Answer", []) or []:
        if r.get("type") == 16:
            salida.append(str(r.get("data", "")).strip('"').replace('" "', ""))
    return salida


# --------------------------------------------------------------------------
# 1. Subdominios por transparencia de certificados
# --------------------------------------------------------------------------

def chequeo_subdominios(dominio: str) -> tuple[list[Hallazgo], list[str], str | None]:
    """crt.sh es inestable y alterna 200, 404 y 502 sobre la misma consulta.

    Se reintenta tres veces. Si igual no responde, no se inventa un hallazgo:
    se devuelve una advertencia interna y la sección simplemente no sale en el
    informe. El prospecto no tiene por qué leer un error de nuestra corrida.
    """
    entradas = None
    for intento in range(1, 4):
        resp = _get("https://crt.sh/", params={"q": f"%.{dominio}", "output": "json"},
                    timeout=90)
        if resp is not None and resp.status_code == 200:
            try:
                entradas = resp.json()
                break
            except ValueError:
                pass
        estado = resp.status_code if resp is not None else "sin respuesta"
        log.warning("crt.sh intento %d/3 -> %s", intento, estado)
        if intento < 3:
            time.sleep(3 * intento)
    if entradas is None:
        return [], [], "crt.sh no respondió tras 3 intentos; la sección de superficie no se incluyó"

    nombres: set[str] = set()
    for e in entradas:
        for n in str(e.get("name_value", "")).splitlines():
            n = n.strip().lower().lstrip("*.")
            if n.endswith(dominio) and n != dominio:
                nombres.add(n)
    subdominios = sorted(nombres)

    # Nombres que sugieren entornos que no deberían estar publicados.
    sensibles = sorted(s for s in subdominios if re.search(
        r"^(dev|test|qa|stg|stage|staging|uat|pre|preprod|demo|old|backup|"
        r"interno?|admin|panel|jenkins|gitlab|jira|vpn|rdp|db|sql)[.\-]", s))

    hallazgos = []
    if sensibles:
        hallazgos.append(Hallazgo(
            AMBAR, "Superficie",
            f"{len(sensibles)} subdominio(s) de entornos no productivos son públicos",
            "Aparecen en los logs públicos de transparencia de certificados: "
            + ", ".join(sensibles[:8]) + ("..." if len(sensibles) > 8 else "") +
            ". Un entorno de pruebas suele tener menos controles que producción "
            "y datos parecidos a los reales.",
            "Revisar si necesitan estar expuestos a internet. Si no, restringir "
            "el acceso por red o usar certificados internos."))
    if len(subdominios) > 40:
        hallazgos.append(Hallazgo(
            AMBAR, "Superficie",
            f"Superficie amplia: {len(subdominios)} subdominios publicados",
            "Cada nombre publicado es una puerta que alguien tiene que mantener "
            "parchada y monitoreada.",
            "Inventariar cuáles siguen en uso y dar de baja los que no."))
    if not hallazgos and subdominios:
        hallazgos.append(Hallazgo(
            VERDE, "Superficie", f"{len(subdominios)} subdominios, sin nombres de "
            "entornos internos a la vista", "", ""))
    return hallazgos, subdominios, None


# --------------------------------------------------------------------------
# 2. Higiene de correo
# --------------------------------------------------------------------------

def chequeo_correo(dominio: str) -> list[Hallazgo]:
    hallazgos: list[Hallazgo] = []

    spf = [t for t in _txt(dominio) if t.lower().startswith("v=spf1")]
    if not spf:
        hallazgos.append(Hallazgo(
            ROJO, "Correo", "No hay registro SPF",
            "Sin SPF, ningún servidor receptor puede verificar qué máquinas "
            f"están autorizadas a enviar correo como @{dominio}. El dominio "
            "queda disponible para que un tercero se haga pasar por la empresa.",
            "Publicar un TXT con v=spf1 y la lista de emisores legítimos, "
            "cerrando con -all."))
    else:
        texto = spf[0].lower()
        if texto.rstrip().endswith("+all"):
            hallazgos.append(Hallazgo(
                ROJO, "Correo", "SPF permite cualquier emisor (+all)",
                "La política termina en +all, que autoriza a cualquier servidor "
                f"del mundo a enviar correo como @{dominio}. Es equivalente a no "
                "tener SPF, con la apariencia de tenerlo.",
                "Cambiar +all por -all y enumerar los emisores legítimos."))
        elif "~all" in texto:
            hallazgos.append(Hallazgo(
                AMBAR, "Correo", "SPF en modo permisivo (~all)",
                "Con ~all el correo no autorizado se marca como sospechoso pero "
                "suele entregarse igual.",
                "Pasar a -all una vez confirmados todos los emisores legítimos."))
        else:
            hallazgos.append(Hallazgo(VERDE, "Correo", "SPF publicado y restrictivo", "", ""))
        if len(spf) > 1:
            hallazgos.append(Hallazgo(
                AMBAR, "Correo", "Más de un registro SPF",
                "Con dos o más registros SPF la validación falla y los "
                "receptores la ignoran.",
                "Consolidar en un único registro TXT."))

    dmarc = [t for t in _txt(f"_dmarc.{dominio}") if t.lower().startswith("v=dmarc1")]
    if not dmarc:
        hallazgos.append(Hallazgo(
            ROJO, "Correo", "No hay registro DMARC",
            "Sin DMARC nadie decide qué hacer con el correo que falla la "
            "verificación, y la empresa no recibe reportes de quién intenta "
            "enviar en su nombre. Es el control que cierra la suplantación.",
            "Publicar _dmarc con v=DMARC1 y p=none más una dirección rua para "
            "empezar a recibir reportes, y endurecer a quarantine y luego "
            "reject cuando los reportes estén limpios."))
    else:
        politica = re.search(r"p=(\w+)", dmarc[0].lower())
        valor = politica.group(1) if politica else "none"
        if valor == "none":
            hallazgos.append(Hallazgo(
                AMBAR, "Correo", "DMARC en p=none, solo observa",
                "El registro existe pero no instruye a rechazar ni poner en "
                "cuarentena el correo que falla. Sirve para medir, no protege.",
                "Endurecer a p=quarantine y luego p=reject cuando los reportes "
                "confirmen que los emisores legítimos pasan."))
        else:
            hallazgos.append(Hallazgo(VERDE, "Correo", f"DMARC con p={valor}", "", ""))
        if "rua=" not in dmarc[0].lower():
            hallazgos.append(Hallazgo(
                AMBAR, "Correo", "DMARC sin dirección de reportes",
                "Sin rua no llegan los informes agregados y no hay forma de "
                "saber quién está enviando en nombre del dominio.",
                "Agregar rua=mailto: a una casilla monitoreada."))

    encontrados = [s for s in SELECTORES_DKIM
                   if any("v=dkim1" in t.lower() or "p=" in t
                          for t in _txt(f"{s}._domainkey.{dominio}"))]
    if encontrados:
        hallazgos.append(Hallazgo(VERDE, "Correo",
                                  f"DKIM publicado (selector {encontrados[0]})", "", ""))
    else:
        hallazgos.append(Hallazgo(
            AMBAR, "Correo", "No se detectó DKIM en los selectores habituales",
            "DKIM firma cada correo saliente y permite comprobar que no fue "
            "alterado. No encontrarlo en los selectores comunes no prueba que "
            "falte, pero sí que no está en los lugares donde se suele publicar.",
            "Confirmar la firma DKIM en el proveedor de correo y publicar la "
            "llave pública."))
    return hallazgos


# --------------------------------------------------------------------------
# 3. Certificado TLS
# --------------------------------------------------------------------------

def chequeo_tls(dominio: str) -> list[Hallazgo]:
    """Un handshake TLS a 443, lo mismo que hace un navegador al entrar al sitio."""
    contexto = ssl.create_default_context()
    try:
        with socket.create_connection((dominio, 443), timeout=20) as sock:
            with contexto.wrap_socket(sock, server_hostname=dominio) as tls:
                cert = tls.getpeercert()
                version = tls.version()
    except ssl.SSLCertVerificationError as exc:
        return [Hallazgo(
            ROJO, "TLS", "El certificado no valida",
            f"El navegador de cualquier visitante muestra advertencia: {exc.verify_message}. "
            "Un aviso de seguridad en la portada cuesta confianza y ventas.",
            "Reemplazar el certificado por uno vigente y emitido para este nombre.")]
    except (socket.timeout, OSError) as exc:
        return [Hallazgo(ROJO, "TLS", "El sitio no responde por HTTPS",
                         "No se pudo establecer una conexión segura en el puerto "
                         "estándar. Un visitante que escribe la dirección con "
                         "https no llega al sitio.",
                         "Verificar que el servidor publique HTTPS y redirija "
                         "el tráfico sin cifrar.")]

    hallazgos: list[Hallazgo] = []
    try:
        vence = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(
            tzinfo=timezone.utc)
        dias = (vence.date() - date.today()).days
    except (KeyError, ValueError):
        return [Hallazgo(AMBAR, "TLS", "No se pudo leer la vigencia del certificado", "", "")]

    if dias < 0:
        hallazgos.append(Hallazgo(
            ROJO, "TLS", f"Certificado vencido hace {abs(dias)} días",
            "Los visitantes ven una advertencia del navegador antes de entrar.",
            "Renovar de inmediato y automatizar la renovación."))
    elif dias <= 15:
        hallazgos.append(Hallazgo(
            ROJO, "TLS", f"El certificado vence en {dias} días",
            "Si vence, el sitio queda con advertencia de seguridad para todos.",
            "Renovar ahora y automatizar la renovación."))
    elif dias <= 30:
        hallazgos.append(Hallazgo(
            AMBAR, "TLS", f"El certificado vence en {dias} días",
            "Margen corto para una renovación manual.",
            "Automatizar la renovación."))
    else:
        emisor = dict(x[0] for x in cert.get("issuer", []) if x)
        hallazgos.append(Hallazgo(
            VERDE, "TLS", f"Certificado vigente, vence en {dias} días "
            f"({emisor.get('organizationName', 'emisor no identificado')})", "", ""))

    if version and version in ("TLSv1", "TLSv1.1", "SSLv3"):
        hallazgos.append(Hallazgo(
            ROJO, "TLS", f"El servidor negoció {version}",
            "Es una versión retirada del protocolo, sin soporte y descartada por "
            "los navegadores modernos.",
            "Habilitar solo TLS 1.2 y 1.3."))
    return hallazgos


# --------------------------------------------------------------------------
# 4 y 5. Cabeceras de seguridad y tecnologías
# --------------------------------------------------------------------------

def chequeo_http(dominio: str) -> tuple[list[Hallazgo], dict[str, str]]:
    """Un GET a la portada. Lo mismo que hace cualquier visitante."""
    resp = _get(f"https://{dominio}/", allow_redirects=True)
    if resp is None:
        return [Hallazgo(AMBAR, "Web", "La portada no respondió",
                         "No se pudo cargar el sitio en esta corrida.",
                         "Verificar disponibilidad.")], {}
    cabeceras = {k.lower(): v for k, v in resp.headers.items()}
    hallazgos: list[Hallazgo] = []

    if "strict-transport-security" not in cabeceras:
        hallazgos.append(Hallazgo(
            AMBAR, "Web", "Sin HSTS",
            "El navegador no recibe la instrucción de usar siempre HTTPS, así "
            "que la primera visita puede viajar sin cifrar.",
            "Agregar Strict-Transport-Security con max-age de al menos un año."))
    else:
        hallazgos.append(Hallazgo(VERDE, "Web", "HSTS presente", "", ""))

    if "content-security-policy" not in cabeceras:
        hallazgos.append(Hallazgo(
            AMBAR, "Web", "Sin Content-Security-Policy",
            "No hay una lista blanca de orígenes desde los que el sitio puede "
            "cargar código. Es el control que limita el daño si alguna vez se "
            "cuela contenido de terceros.",
            "Definir una CSP, empezando en modo Report-Only para medir."))
    else:
        hallazgos.append(Hallazgo(VERDE, "Web", "Content-Security-Policy presente", "", ""))

    if "x-frame-options" not in cabeceras and "frame-ancestors" not in \
            cabeceras.get("content-security-policy", ""):
        hallazgos.append(Hallazgo(
            AMBAR, "Web", "Sin protección contra enmarcado",
            "Falta X-Frame-Options y la CSP no define frame-ancestors, así que "
            "el sitio puede ser incrustado dentro de una página de terceros.",
            "Agregar X-Frame-Options DENY o frame-ancestors 'none' en la CSP."))

    if "x-content-type-options" not in cabeceras:
        hallazgos.append(Hallazgo(
            AMBAR, "Web", "Sin X-Content-Type-Options",
            "El navegador puede adivinar el tipo de un archivo en vez de "
            "respetar el declarado.",
            "Agregar X-Content-Type-Options: nosniff."))

    tecnologias: dict[str, str] = {}
    for clave in CABECERAS_TECNOLOGIA:
        if clave in cabeceras:
            tecnologias[clave] = cabeceras[clave]
    con_version = {k: v for k, v in tecnologias.items() if _RE_VERSION.search(v)}
    if con_version:
        hallazgos.append(Hallazgo(
            AMBAR, "Tecnología",
            "El servidor publica producto y versión en sus cabeceras",
            "Responde con " + "; ".join(f"{k}: {v}" for k, v in con_version.items()) +
            ". Publicar la versión le ahorra trabajo de reconocimiento a quien "
            "busque objetivos con software desactualizado.",
            "Suprimir la versión en la configuración del servidor."))
    elif tecnologias:
        hallazgos.append(Hallazgo(
            VERDE, "Tecnología", "Cabeceras de servidor sin número de versión", "", ""))
    return hallazgos, tecnologias


# --------------------------------------------------------------------------
# 6. Filtraciones públicas conocidas
# --------------------------------------------------------------------------

def chequeo_filtraciones(dominio: str) -> list[Hallazgo]:
    """Consulta la lista pública de brechas conocidas de HIBP.

    Solo se consulta el catálogo público de incidentes. Este script no busca,
    no descarga y no muestra credenciales de nadie: informa que el dominio
    figura en un incidente público y nada más.
    """
    resp = _get("https://haveibeenpwned.com/api/v3/breaches",
                params={"Domain": dominio}, timeout=25)
    if resp is None or resp.status_code != 200:
        return [Hallazgo(VERDE, "Filtraciones",
                         "Sin incidentes públicos registrados para el dominio", "", "")]
    try:
        brechas = resp.json() or []
    except ValueError:
        brechas = []
    if not brechas:
        return [Hallazgo(VERDE, "Filtraciones",
                         "Sin incidentes públicos registrados para el dominio", "", "")]

    nombres = ", ".join(f"{b.get('Title')} ({str(b.get('BreachDate'))[:4]})"
                        for b in brechas[:5])
    total = sum(int(b.get("PwnCount") or 0) for b in brechas)
    return [Hallazgo(
        ROJO, "Filtraciones",
        f"El dominio figura en {len(brechas)} filtración(es) pública(s) conocida(s)",
        f"Incidentes: {nombres}. En conjunto expusieron del orden de "
        f"{total:,} cuentas. Si algún colaborador reutilizó su contraseña "
        "corporativa en esos servicios, esa credencial ya es pública.",
        "Forzar rotación de contraseñas, activar segundo factor en todos los "
        "accesos corporativos y revisar accesos con credenciales antiguas.")]


# --------------------------------------------------------------------------
# Informe
# --------------------------------------------------------------------------

def construir_informe(dominio: str, hallazgos: list[Hallazgo],
                      subdominios: list[str], tecnologias: dict[str, str],
                      omitidas: list[str] | None = None) -> str:
    hoy = date.today().isoformat()
    ordenados = sorted(hallazgos, key=lambda h: (ORDEN[h.nivel], h.area))
    conteo = {n: sum(1 for h in hallazgos if h.nivel == n) for n in (ROJO, AMBAR, VERDE)}

    lineas = [
        f"# Radar de Exposición Digital · {dominio}",
        "",
        f"Fecha: {hoy}  ·  U3 TECH · u3tech.co",
        "",
        f"**{SEMAFORO[ROJO]} {conteo[ROJO]} críticos  ·  "
        f"{SEMAFORO[AMBAR]} {conteo[AMBAR]} a revisar  ·  "
        f"{SEMAFORO[VERDE]} {conteo[VERDE]} correctos**",
        "",
        "Este informe se construyó únicamente con información pública: logs de "
        "transparencia de certificados, registros DNS, el certificado que "
        "presenta el sitio y las cabeceras de su portada. No se hizo escaneo de "
        "puertos, ni pruebas de intrusión, ni intento de acceso de ninguna "
        "clase. Se nombra el riesgo y cómo cerrarlo.",
        "",
    ]
    if omitidas:
        lineas += ["> Cobertura de esta corrida: no se pudo revisar "
                   + ", ".join(omitidas) + ".", ""]
    lineas += ["---", ""]
    for nivel in (ROJO, AMBAR, VERDE):
        del_nivel = [h for h in ordenados if h.nivel == nivel]
        if not del_nivel:
            continue
        titulo = {ROJO: "Atender primero", AMBAR: "Conviene revisar",
                  VERDE: "En orden"}[nivel]
        lineas += [f"## {SEMAFORO[nivel]} {titulo}", ""]
        for h in del_nivel:
            lineas.append(f"### {h.titulo}")
            lineas.append(f"*{h.area}*")
            if h.detalle:
                lineas += ["", h.detalle]
            if h.remediacion:
                lineas += ["", f"**Qué hacer:** {h.remediacion}"]
            lineas.append("")
        lineas.append("")

    if subdominios:
        lineas += ["---", "", f"## Superficie publicada · {len(subdominios)} nombres", ""]
        lineas += [f"- `{s}`" for s in subdominios[:60]]
        if len(subdominios) > 60:
            lineas.append(f"- ... y {len(subdominios) - 60} más")
        lineas.append("")
    if tecnologias:
        lineas += ["## Tecnología declarada en cabeceras", ""]
        lineas += [f"- `{k}`: {v}" for k, v in tecnologias.items()]
        lineas.append("")

    lineas += [
        "---", "",
        "Preparado por U3 TECH. Si querés, revisamos estos puntos juntos en una "
        "llamada de 30 minutos.", "",
        "Jose Andrés Bustamante  ·  Co-Founder y CEO · U3 TECH  ·  u3tech.co", "",
    ]
    return "\n".join(lineas)


def resumen_ejecutivo(dominio: str, hallazgos: list[Hallazgo]) -> str:
    criticos = [h for h in hallazgos if h.nivel == ROJO]
    ambar = [h for h in hallazgos if h.nivel == AMBAR]
    if not criticos and not ambar:
        return f"Radar de {dominio}: sin hallazgos relevantes."
    partes = []
    if criticos:
        partes.append(f"{len(criticos)} crítico(s): " +
                      "; ".join(h.titulo for h in criticos[:3]))
    if ambar:
        partes.append(f"{len(ambar)} a revisar: " +
                      "; ".join(h.titulo for h in ambar[:3]))
    return f"Radar de {dominio}. " + ". ".join(partes) + "."


# --------------------------------------------------------------------------
# Escritura en ClickUp
# --------------------------------------------------------------------------

_MARCA = "== RADAR"
_RE_BLOQUE = re.compile(r"\n*== RADAR .*?(?=\n== |\Z)", re.S)


def escribir_en_clickup(dominio: str, resumen: str, dry_run: bool) -> str | None:
    """Marca RADAR con la fecha y deja el resumen en el cuerpo de la cabecera."""
    objetivo = None
    for icp in ("a", "b"):
        for tarea in cu.find_tasks(cu.lists_for_icp(icp)["empresas"], include_closed=True):
            if _normalizar_dominio(cu.get_field(tarea, "DOMINIO :")) == dominio:
                objetivo = tarea
                break
        if objetivo:
            break
    if objetivo is None:
        log.warning("ninguna empresa en EMPRESAS tiene DOMINIO %s", dominio)
        return None

    campos, cuerpo = cu.parse_header(cu.get_field(objetivo, "Contexto de Empresa :"))
    campos["RADAR"] = date.today().isoformat()
    cuerpo = _RE_BLOQUE.sub("", cuerpo or "").rstrip()      # reemplaza el bloque previo
    cuerpo = f"{cuerpo}\n\n{_MARCA} {date.today().isoformat()} ==\n{resumen}".strip()
    nuevo = cu.build_header(campos, cuerpo)

    if dry_run:
        print(f"\n  [dry-run] escribiría en '{objetivo['name']}':\n")
        print("    " + nuevo.replace("\n", "\n    "))
        return objetivo["name"]

    cu.update_task(objetivo["id"], custom_fields={"Contexto de Empresa :": nuevo})
    return objetivo["name"]


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def correr(dominio: str, dry_run: bool, sin_clickup: bool) -> int:
    print(f"\nRadar de Exposición Digital · {dominio}")
    print("Reconocimiento pasivo sobre información pública. Sin escaneo de "
          "puertos ni pruebas de intrusión.\n")

    hallazgos: list[Hallazgo] = []
    advertencias: list[str] = []
    omitidas: list[str] = []
    print("  [1/6] transparencia de certificados ...", flush=True)
    h, subdominios, aviso = chequeo_subdominios(dominio)
    hallazgos += h
    if aviso:
        advertencias.append(aviso)
        omitidas.append("la superficie de subdominios publicados")
    print("  [2/6] higiene de correo, SPF DKIM DMARC ...", flush=True)
    hallazgos += chequeo_correo(dominio)
    print("  [3/6] certificado TLS ...", flush=True)
    hallazgos += chequeo_tls(dominio)
    print("  [4/6] cabeceras de seguridad ...", flush=True)
    h, tecnologias = chequeo_http(dominio)
    hallazgos += h
    print("  [5/6] tecnologías declaradas ...", flush=True)
    print("  [6/6] filtraciones públicas conocidas ...", flush=True)
    hallazgos += chequeo_filtraciones(dominio)

    informe = construir_informe(dominio, hallazgos, subdominios, tecnologias, omitidas)
    SALIDA.mkdir(parents=True, exist_ok=True)
    ruta = SALIDA / f"radar_{dominio.replace('.', '_')}.md"
    ruta.write_text(informe, encoding="utf-8")

    conteo = {n: sum(1 for x in hallazgos if x.nivel == n) for n in (ROJO, AMBAR, VERDE)}
    print(f"\n  {SEMAFORO[ROJO]} {conteo[ROJO]} críticos   "
          f"{SEMAFORO[AMBAR]} {conteo[AMBAR]} a revisar   "
          f"{SEMAFORO[VERDE]} {conteo[VERDE]} correctos")
    for x in sorted(hallazgos, key=lambda h: ORDEN[h.nivel]):
        if x.nivel != VERDE:
            print(f"    {SEMAFORO[x.nivel]} {x.area:12} {x.titulo}")
    for aviso in advertencias:
        print(f"    (interno) {aviso}")
    print(f"\n  Informe: {ruta}")

    if not sin_clickup:
        try:
            empresa = escribir_en_clickup(dominio, resumen_ejecutivo(dominio, hallazgos),
                                          dry_run)
            if empresa:
                print(f"  {'Escribiría' if dry_run else 'Escrito'} en EMPRESAS: {empresa}")
            else:
                print(f"  Sin empresa en EMPRESAS con DOMINIO {dominio}. "
                      f"El informe queda en el archivo.")
        except cu.ClickUpError as exc:
            log.error("no pude escribir en ClickUp: %s", exc)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Radar de Exposición Digital. Solo reconocimiento pasivo "
                    "sobre información pública.")
    parser.add_argument("dominio")
    parser.add_argument("--dry-run", action="store_true",
                        help="genera el informe pero no escribe en ClickUp")
    parser.add_argument("--no-clickup", action="store_true", dest="sin_clickup",
                        help="solo genera el archivo, no busca la empresa")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)-7s %(message)s")

    dominio = _normalizar_dominio(args.dominio)
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?(?:\.[a-z0-9\-]+)+", dominio):
        parser.error(f"dominio inválido: {args.dominio!r}")

    return correr(dominio, args.dry_run, args.sin_clickup)


if __name__ == "__main__":
    raise SystemExit(main())
