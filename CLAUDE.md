# U3 TECH · Máquina de prospección outbound

Repositorio de la máquina de prospección outbound de U3 TECH para Guatemala y
Centroamérica.

**La especificación y única autoridad es [`workflows/outbound_u3tech_v2.md`](workflows/outbound_u3tech_v2.md).**
Este archivo es el manual operativo del agente. Si algo acá contradice al
workflow, gana el workflow y hay que corregir este archivo.

---

## Arquitectura WAT

Tres capas, con responsabilidades que no se mezclan.

### 1. Workflow — el SOP en markdown

`workflows/*.md`. Es la especificación: decisiones tomadas, IDs de
infraestructura, definición de ICP, convenciones de codificación, prompts de
construcción, errores conocidos. Documento vivo pero **de autoridad humana**:
lo edita Jose, no el agente.

### 2. Agent — el orquestador

Claude Code. Lee el workflow, decide **qué** hacer y **con qué contenido**:
qué empresa entra, qué texto lleva un correo, qué contexto se escribe en la
cabecera, cuándo escalar una decisión al humano. No ejecuta escrituras a mano
contra las APIs; llama a las tools.

### 3. Tools — la ejecución determinística

`tools/*.py`. Scripts de Python idempotentes que hacen **cuándo** y **cómo**:
fechas, paginación, reintentos, deduplicación, escritura a ClickUp y Apollo.
Sin creatividad, sin decisiones de negocio, sin llamadas a modelos salvo donde
el workflow lo indica explícitamente.

> **Regla de oro del workflow: Claude decide el contenido. El script decide las fechas.**

Supervisión humana en Cowork (sección 9 del workflow). Programación por cron
(sección 8).

---

## Layout de directorios

```
.
├── CLAUDE.md                  # este archivo, manual operativo del agente
├── .env                       # llaves, NUNCA se commitea
├── .gitignore
├── workflows/
│   └── outbound_u3tech_v2.md  # SOP y autoridad
├── tools/
│   ├── config.json            # IDs de listas, campos, estatus, UUID de dropdowns
│   ├── clickup_helper.py      # capa compartida de acceso a ClickUp
│   ├── build_lead_list.py     # fase empresas y fase contactos, Apollo -> ClickUp
│   ├── enroll_sequence.py     # motor de cadencia, 14 pasos
│   ├── generate_emails.py     # redacción con Claude
│   ├── system_status.py       # tablero de una pantalla
│   └── radar.py               # Radar de Exposición Digital
├── .tmp/                      # salidas intermedias, no se commitea
├── chrome-extension/          # apoyo de LinkedIn
└── venv/                      # entorno virtual, no se commitea
```

Estado actual: solo existen `workflows/` y `tools/config.json`. Los scripts se
construyen en el orden de los prompts 3 a 9 de la sección 5 del workflow.

Variables de entorno (sección 4): `ANTHROPIC_API_KEY`, `APOLLO_API_KEY`,
`CLICKUP_API_KEY`, `CLICKUP_WORKSPACE_ID`, `SENDER_EMAIL`, `INSTANTLY_API_KEY`.

---

## Reglas

### R1 · Nunca crear ni sobrescribir workflows sin preguntar

Los archivos de `workflows/` no se crean, no se editan y no se sobrescriben sin
autorización explícita de Jose en el momento. Ni para "corregir" una
inconsistencia, ni para agregar una sección, ni para actualizar una versión.
Si detectás que el workflow está mal o incompleto: **decilo y pará**. La
propuesta de cambio se presenta, no se aplica.

### R2 · Antes de construir algo nuevo, revisar si ya existe una tool que lo cubra

Antes de escribir cualquier script, función o helper: leer `tools/` y ver qué
hay. La lógica de ClickUp vive en `clickup_helper.py` y no se reimplementa en
ningún otro archivo. Si una tool existente cubre el 80 por ciento del caso, se
extiende esa tool; no se crea una paralela. Código duplicado contra estas APIs
es cómo se producen escrituras divergentes que nadie detecta.

### R3 · `--dry-run` obligatorio, y siempre se corre primero

Todo script que **gaste créditos de API** (Apollo, Anthropic) o **mande correo**
lleva flag `--dry-run`.

- `--dry-run` imprime exactamente qué haría — qué crearía, qué escribiría, a qué
  lista, con qué valores — y **no toca ninguna API externa**.
- El dry-run **se corre siempre primero** y se revisa la salida antes de la
  corrida real. Sin excepción, tampoco en cron ni en corridas repetidas.
- Los créditos de Apollo son escasos: filtrar `contact_email_status` a
  `verified` y `likely_to_engage` **antes** de enriquecer.
- Topes de volumen: `enroll_sequence.py` default 15, tope 25; arriba de 25 hay
  que escribir `CONFIRMO`.

### R4 · CRÍTICA · No se crean campos personalizados ni estatus en ClickUp

**Cero modificaciones a la estructura de ClickUp.** No se crea ni un campo
personalizado, ni un estatus, ni una lista, ni una carpeta. La infraestructura
de la sección 1 del workflow es la que hay y es la que se usa.

Todo estado que "faltaría" se codifica con las convenciones de la **sección 2**,
usando primitivas nativas:

**a) Nombre de tarea en SECUENCIA** — fuente de verdad estructural, de ahí se
parsea ICP, contacto, paso y canal:

```
U3 · {ICP}-{contactoID} · P{paso:02d} · {Canal} · {Nombre}
U3 · B-0042 · P05 · Correo · Marcela Soriano
```

**b) Prioridad nativa** — codifica el estado lógico. La API usa enteros:
`1=urgent · 2=high · 3=normal · 4=low · null=ninguna`.

| Contexto | Estado lógico | Status | Prioridad |
|---|---|---|---|
| SECUENCIA | Generado, sin revisar | `draft` | (vacía) |
| SECUENCIA | Aprobado, listo para enviar | `draft` | `urgent` |
| SECUENCIA | Descartado | `draft` | `low` |
| SECUENCIA | Enviado o ejecutado | `complete` | (indiferente) |
| EMPRESAS | Pendiente de revisión | `por ser contactado` | (vacía) |
| EMPRESAS | Aprobada, lista para bajar contactos | `por ser contactado` | `urgent` |
| EMPRESAS | Descartada | `rechazado` | (indiferente) |
| EMPRESAS | Contactos enrolados | `en secuencia` | (indiferente) |
| CONTACTOS | Perfil Decisor | — | `urgent` |
| CONTACTOS | Perfil Champion | — | `high` |
| CONTACTOS | Perfil Validador | — | `normal` |

Filtrar SECUENCIA por prioridad Urgent en el tablero da exactamente la cola de
envío.

**c) Cabecera estructurada en campos de texto** — los campos `text` arrancan con
un bloque de pares `CLAVE: valor`, luego `---`, luego texto libre. Se lee y se
escribe con `parse_header` / `build_header` de `clickup_helper.py`, nunca a mano.

`Contexto de Empresa :` → `SENAL`, `PLATAFORMA`, `DEVS_INTERNOS`, `RADAR`, `CICLO`
`Contexto de la persona :` → `PERFIL`, `FUENTE`, `SENAL`

```
SENAL: Plataforma en producción
PLATAFORMA: portal de clientes en app.ejemplo.com
DEVS_INTERNOS: 2
RADAR: 2026-08-20
CICLO: 2026-08-18
---
Texto libre acá.
```

**d) Otras convenciones nativas**

- Threading de Gmail: `Gmail thread ID :` guarda `threadId|messageId` separado
  por pipe. Un campo, dos datos.
- Fecha de ciclo: no hace falta campo, se usa el `date_created` que devuelve la
  API de ClickUp.

Si mañana Jose decide crear los campos de verdad, el parser se cambia en un solo
archivo. Esa es la razón de que todo pase por `clickup_helper.py`.

---

## Errores conocidos (sección 10 del workflow)

| Error | Causa | Prevención |
|---|---|---|
| Apollo devuelve 422 | Llave en query string o body | Header `X-Api-Key` |
| Dropdown de ClickUp queda vacío | Se pasó el nombre de la opción | UUID desde `config.json` |
| Campos personalizados no aparecen | Falta `include_custom_fields` | Siempre incluirlo |
| Seguimiento sale como pitch completo | Paso padre sin enviar al generar | Candado de Gmail thread ID |
| Token de Google sin scope | Scopes incompletos | Borrar `token.json` y reautenticar |
| Extensión de Chrome con errores fantasma | Content script zombie | Refrescar LinkedIn con Cmd R |
| Contactos duplicados entre ciclos | Falta dedup por Apollo ID | Cruzar antes de crear |

Consecuencias operativas de esta tabla, para tenerlas presentes al escribir código:

- El **candado de Gmail thread ID** es obligatorio en `generate_emails.py`: si el
  paso es 8, 11 o 14 y la tarea padre no tiene `Gmail thread ID :` poblado, **no
  se genera** y se deja log. Es un bug conocido del sistema del que partimos.
- Los dropdowns (`Steps secuencia :`, `Tamaño (colaboradores) :`, `Tipo :`) se
  escriben **por UUID de opción**. Con el nombre, ClickUp falla en silencio y el
  campo queda vacío. Los UUID están pendientes de capturar en `config.json`.
- Reintento con backoff ante 429: máximo 3 intentos, espera de 10s.
- Fechas de ClickUp en timestamps de milisegundos.

---

## Puntos de control humano

Dos pasos que **no se automatizan** y donde se gana la calidad:

1. **Revisión de empresas** (después de `--phase empresas`): Jose entra al
   dominio de cada empresa y confirma que tiene plataforma propia en producción.
   Aprobadas → prioridad `urgent`. Las demás → status `rechazado`.
2. **Revisión de correos** (sección 9): Jose aprueba, cambia o descarta cada
   borrador desde Cowork. Aprobar → `urgent`. Descartar → `low`.

## Decisión abierta

**Sección 11 del workflow: quién manda los correos, Instantly o Gmail propio.**
Sin resolver. No se escribe `send_emails.py` ni `push_to_instantly.py` hasta que
Jose decida. El bloque de envío del cron depende de esto.

---

U3 TECH · u3tech.co
