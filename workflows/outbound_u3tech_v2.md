# Workflow: Máquina de prospección outbound — U3 TECH

Versión 2.0 · 18 de agosto de 2026
Cambios respecto de v1: cero modificaciones a ClickUp, geografía Guatemala y Centroamérica, ICP A redefinido por capital familiar, decisión pendiente sobre Instantly.

---

## 0. Decisiones tomadas

| Decisión | Valor |
|---|---|
| Orquestador | Claude Code + cron |
| Supervisión | Cowork |
| Capa de datos | Apollo.io |
| CRM y control | ClickUp, **sin agregar campos ni estatus** |
| Geografía | Guatemala y Centroamérica |
| Buzón emisor | jose@u3tech.info |
| Motor de cadencia | `enroll_sequence.py` |
| **Envío de correo** | **PENDIENTE: Instantly o Gmail propio. Ver sección 11** |

**Regla de oro:** Claude decide el contenido. El script decide las fechas.

---

## 1. Infraestructura actual, sin cambios

```
Workspace 9011309867 · Space U3Tech 90111392363

PROSPECCIÓN ICP A (90118225069)
  EMPRESAS   901114270245
  CONTACTOS  901114166128
  SECUENCIA  901114270238

PROSPECCIÓN ICP B (90118241361)
  EMPRESAS   901114301674
  CONTACTOS  901114301675
  SECUENCIA  901114301676
```

### Estatus configurados

| Lista | Estatus |
|---|---|
| EMPRESAS | `por ser contactado` · `en secuencia` · `rechazado` · `complete` |
| CONTACTOS | `nuevo` · `intentando` · `conectado` · `no calificado` · `calificado` |
| SECUENCIA | `draft` · `complete` |

### Campos personalizados existentes

Compartidos a nivel space, mismo ID en ambas carpetas.

| Campo | ID | Tipo | Lista |
|---|---|---|---|
| `ID :` | `6e0c453a-484f-46f6-859a-ac52ae75fb19` | short_text | las 3 |
| `Empresa:` | `3be6f6bc-75c2-46fb-9d98-0d5109419166` | short_text | EMPRESAS, CONTACTOS |
| `Apollo ID :` | `7d724573-0c36-45da-aa69-cfbaad0f3302` | short_text | EMPRESAS, CONTACTOS |
| `Steps secuencia :` | `03644630-f85f-4a23-9813-c627fa9a188d` | dropdown 1 a 14 | CONTACTOS, SECUENCIA |
| `DOMINIO :` | `15f1b445-f863-4eac-90d2-8ba088ea11a7` | url | EMPRESAS |
| `Industria` | `3c945c1c-23b5-44cb-933d-787b8ac5fff7` | short_text | EMPRESAS |
| `Pais` | `2aed75d9-4fdc-4b95-8ec3-921340fa9ee6` | short_text | EMPRESAS |
| `Tamaño (colaboradores) :` | `0e3c13d6-c271-4856-8fcf-a338960ce0e5` | dropdown | EMPRESAS |
| `Contexto de Empresa :` | `18ce7868-2f89-4f63-a822-a2fdd46da8d0` | text | EMPRESAS |
| `Correo` | `74ba540f-7890-4492-af11-ac288486c64b` | email | CONTACTOS |
| `Telefono` | `b6687052-1e18-40e4-9442-fb2194cf77ff` | phone | CONTACTOS |
| `Linkedin` | `1d881441-4c15-4bd9-93d6-2823b3b5c1ef` | short_text | CONTACTOS |
| `Contexto de la persona :` | `bf90ea67-0cd0-4a03-821f-0439c75c3a31` | text | CONTACTOS |
| `Tipo :` | `02e55b7a-152f-4e15-8dd5-3f1feeed2d12` | dropdown | CONTACTOS |
| `Fecha de Última Interacción` | `370d35b2-1a3f-4c23-81a9-40cb500b28fe` | date | CONTACTOS |
| `Asunto :` | `039d0bd6-8959-480c-8a96-860175fb3824` | text | SECUENCIA |
| `Cuerpo del correo :` | `dd1eed58-419f-4591-ac38-220702adcbe8` | text | SECUENCIA |
| `Gmail thread ID :` | `4dffff68-0fac-49c2-8f44-7c3887e6b562` | short_text | SECUENCIA |
| `ID de correo :` | `2946d49a-6bf7-4ce1-98e9-de68746af8f6` | short_text | SECUENCIA |
| `Fecha de envío :` | `925dd838-2db5-4e7e-9588-4686caf83ca1` | text | SECUENCIA |

Los UUID de las opciones de dropdown están en la respuesta de `GET /api/v2/list/{id}/field`. El script los captura solo en la fase de config.

---

## 2. Convenciones de codificación

Todo lo que faltaba se resuelve con primitivas nativas. Ningún campo nuevo.

### 2.1 Nombre de tarea en SECUENCIA

```
U3 · {ICP}-{contactoID} · P{paso} · {Canal} · {Nombre}

Ejemplo: U3 · B-0042 · P05 · Correo · Marcela Soriano
```

De ahí se parsea el ICP, el contacto, el paso y el canal. Es la fuente de verdad estructural, igual que el prefijo "Simón D1" del sistema de Alexis.

### 2.2 Estado del paso, vía prioridad nativa

| Estado lógico | Status | Prioridad |
|---|---|---|
| Generado, sin revisar | `draft` | (vacía) |
| Aprobado, listo para enviar | `draft` | `urgent` |
| Descartado | `draft` | `low` |
| Enviado o ejecutado | `complete` | (indiferente) |

En el tablero de ClickUp, filtrar SECUENCIA por prioridad Urgent te da exactamente la cola de envío.

### 2.3 Perfil del contacto, vía prioridad nativa

| Perfil | Prioridad en CONTACTOS |
|---|---|
| Decisor | `urgent` |
| Champion | `high` |
| Validador | `normal` |

### 2.4 Cabecera estructurada en campos de texto

`Contexto de Empresa :` arranca siempre con este bloque, seguido de `---` y luego texto libre:

```
SENAL: Plataforma en producción
PLATAFORMA: portal de clientes en app.ejemplo.com
DEVS_INTERNOS: 2
RADAR: 2026-08-20
CICLO: 2026-08-18
---
Distribuidora de equipo médico con presencia en GT y SV. Portal de pedidos
propio construido en 2021, sin actualizaciones visibles desde 2023...
```

`Contexto de la persona :` arranca igual:

```
PERFIL: Decisor
FUENTE: Apollo
SENAL: publicó sobre migración a la nube en julio
---
...
```

Regex simple para leer, legible para vos en la interfaz. Si mañana creás los campos de verdad, el parser se cambia en un solo archivo.

### 2.5 Threading de Gmail

`Gmail thread ID :` guarda `threadId|messageId` separado por pipe. Un solo campo, dos datos.

### 2.6 Fecha de ciclo

No hace falta campo: la API de ClickUp devuelve `date_created` en cada tarea. Filtrar por ahí.

### 2.7 Estado de la empresa en la revisión ICP

| Estado lógico | Status | Prioridad |
|---|---|---|
| Pendiente de revisión | `por ser contactado` | (vacía) |
| Aprobada, lista para bajar contactos | `por ser contactado` | `urgent` |
| Descartada | `rechazado` | (indiferente) |
| Contactos enrolados | `en secuencia` | (indiferente) |

---

## 3. ICP redefinido para Guatemala y Centroamérica

### 3.1 Geografía

```python
CENTROAMERICA = ["Guatemala", "El Salvador", "Honduras", "Nicaragua",
                 "Costa Rica", "Panama", "Belize"]
```

República Dominicana queda como expansión opcional, no en las primeras 8 semanas.

### 3.2 ICP A · Founder con capital familiar

**El cambio importante.** La definición original pedía ronda pre-seed o seed en los últimos 12 meses. En Centroamérica esa lista es de tres dígitos bajos y no sostiene una máquina.

La señal real en esta región es **capital familiar**: alguien joven montando algo propio con dinero de un negocio establecido de la familia. Es exactamente el perfil del mejor caso ya cerrado (27 años, hijo de un desarrollador inmobiliario que le dio el capital) y coincide con la lectura de que la mayoría del tejido empresarial de la región es familiar.

```python
ICP_A = {
    "organization_num_employees_ranges": ["1,10", "11,20"],
    "person_titles": ["Founder", "Co-Founder", "CEO", "Fundador",
                      "Cofundador", "Director General", "Gerente General"],
    "person_locations": CENTROAMERICA,
    "organization_founded_year_min": 2022,
}
```

Señales de compra, en orden:
1. Empresa fundada en los últimos 3 años, de 2 a 20 empleados
2. Crecimiento de headcount en los últimos 6 meses
3. Equipo fundador sin perfil técnico verificable en LinkedIn
4. Apellido que coincide con un grupo empresarial conocido de la región (proxy de capital familiar, se verifica a mano)
5. Vacante técnica reciente o búsqueda de cofundador técnico

Descalificadores: ya tiene CTO o cofundador técnico a tiempo completo, más de 25 empleados, o es una idea sin financiamiento de ningún tipo.

Entry offer: Blueprint de MVP en 48 horas, sin costo. Escalón siguiente: Fast MVP desde 4,000 dólares.

### 3.3 ICP B · Empresa con producto digital en producción

```python
ICP_B = {
    "organization_num_employees_ranges": ["51,100", "101,200", "201,500"],
    "person_titles": ["CTO", "CISO", "Chief Technology Officer",
                      "Director de Tecnologia", "Director de TI",
                      "Gerente de TI", "Director de Operaciones",
                      "Gerente de Producto", "Head of Engineering",
                      "Director General", "Gerente General"],
    "person_locations": CENTROAMERICA,
}
```

En Centroamérica los cargos de dirección de tecnología suelen llamarse Gerente de TI o Jefe de Sistemas, no CTO. Y en empresas de menos de 150 empleados el que decide es el Gerente General. Por eso los títulos genéricos entran en el filtro, cosa que la versión LATAM no hacía.

**Condición obligatoria no filtrable en Apollo:** que tenga plataforma, portal, app o SaaS propio en producción. Se verifica a mano en la revisión de la fase 1, entrando al dominio. Ese es el paso que define la calidad de todo lo demás y no se puede automatizar.

Descalificadores: más de 10 desarrolladores internos, multinacional con compras centralizadas fuera de la región, solo sitio informativo o ecommerce en plataforma cerrada.

Entry offer: Radar de Exposición Digital, sin costo. Escalón: auditoría o pentest de 2,500 a 5,000 dólares. Luego proyecto desde 15,000.

### 3.4 Lista negra

Excluir de toda lista nueva, ya recibieron campañas previas de Apollo:

```
Motoshop VRC · Grupo CLC · Envía de Guatemala · Matus International
```

Más todos los clientes activos y pasados. El script debe cruzar contra la lista `Clientes UDH` (901105567813) antes de crear nada.

### 3.5 Expectativa realista de rendimiento

La cobertura de datos de Apollo en Centroamérica es notablemente más floja que en México o Colombia. Presupuestá:

- De 100 empresas encontradas, de 40 a 60 contactos con correo verificado
- Teléfonos: menos de la mitad de eso
- El universo total del ICP B en la región es de unos cientos de empresas, no miles

Consecuencia operativa: esto no es un juego de volumen. Con 200 cuentas totales sí alcanza el tiempo para hacer Radar bien hecho, comentario en LinkedIn y llamada por cada una. Optimizá profundidad, no cantidad.

---

## 4. Estructura del repo

```bash
mkdir -p ~/u3tech-outbound && cd ~/u3tech-outbound
mkdir -p tools workflows .tmp chrome-extension
python3 -m venv venv && source venv/bin/activate
pip install anthropic requests python-dotenv google-auth-oauthlib google-auth-httplib2 google-api-python-client
printf '.env\ntoken.json\ncredentials.json\n.tmp/\nvenv/\n' > .gitignore
```

`.env`:

```
ANTHROPIC_API_KEY=
APOLLO_API_KEY=
CLICKUP_API_KEY=
CLICKUP_WORKSPACE_ID=9011309867
SENDER_EMAIL=jose@u3tech.info
INSTANTLY_API_KEY=
```

---

## 5. Prompts para Claude Code

### Prompt 1 · Bootstrap

```
Este repo es una máquina de prospección outbound para U3 TECH.
Arquitectura WAT: workflows en markdown como SOP, vos como agente orquestador,
scripts de Python en tools/ para ejecución determinística.

Leé workflows/outbound_u3tech_v2.md completo. Es la especificación y es autoridad.

Creá CLAUDE.md en la raíz con:
- La arquitectura WAT y sus tres capas
- El layout de directorios
- Regla: nunca crear ni sobrescribir workflows sin preguntarme
- Regla: antes de construir algo nuevo, revisar si ya existe una tool que lo cubra
- Regla: todo script que gaste créditos de API o mande correo lleva --dry-run,
  y el dry-run se corre siempre primero
- Regla crítica: NO se crean campos personalizados ni estatus en ClickUp.
  Todo estado se codifica con las convenciones de la sección 2 del workflow
  (nombre de tarea, prioridad nativa, cabecera estructurada en campos de texto)
- La tabla de errores conocidos

Creá .env con las llaves vacías y tools/config.json con los IDs de la sección 1.

No escribas todavía scripts de tools/.
```

### Prompt 2 · Capturar UUIDs de dropdowns

```
Completá tools/config.json con los UUID de las opciones de los campos dropdown.

Consultá GET https://api.clickup.com/api/v2/list/{list_id}/field para las seis
listas de la sección 1 del workflow, con la llave en el header Authorization.

Guardá en config.json, por cada dropdown, un mapa nombre de opción -> UUID.
Los dropdowns relevantes son "Steps secuencia :" (1 a 14),
"Tamaño (colaboradores) :" y "Tipo :".

Es crítico: la API de ClickUp escribe dropdowns por UUID de opción. Si se pasa
el nombre, la escritura falla en silencio y el campo queda vacío.

Guardá también los IDs de estatus de cada lista, que ya vienen en el workflow.
```

### Prompt 3 · Helper de ClickUp

```
Escribí tools/clickup_helper.py, la capa compartida de acceso a ClickUp.

Funciones:
  create_task(list_id, name, custom_fields=None, due_date=None, status=None,
              priority=None, description=None)
  update_task(task_id, custom_fields=None, status=None, priority=None)
  get_task(task_id)                    -> siempre con include_custom_fields
  find_tasks(list_id, statuses=None, priorities=None, due_before=None,
             created_after=None, include_closed=False)
  get_field(task, field_name)          -> resuelve nombre a id vía config.json
  parse_header(text)                   -> lee la cabecera estructurada
                                          (SENAL:, PERFIL:, RADAR:, etc.)
                                          y devuelve dict + cuerpo libre
  build_header(dict, cuerpo)           -> la operación inversa
  parse_task_name(name)                -> devuelve icp, contacto_id, paso, canal, nombre

Requisitos:
- Llave de CLICKUP_API_KEY en .env, IDs de config.json
- Dropdowns por UUID resuelto desde config.json
- Fechas de ClickUp en timestamps de milisegundos
- Prioridad: la API usa enteros. 1=urgent, 2=high, 3=normal, 4=low, null=ninguna
- Reintento con backoff ante 429, máximo 3 intentos, espera de 10s
- Paginación en find_tasks
- Logging de qué se escribió y dónde

Al final, bajo if __name__ == "__main__", un test manual que cree una tarea de
prueba en SECUENCIA del ICP B (901114301676), le escriba Steps secuencia = 5 y
prioridad urgent, la lea de vuelta verificando que el dropdown quedó escrito,
y la borre.
```

**Corré ese test antes de seguir.** Si el dropdown no se escribe, todo lo demás falla igual y no vas a saber por qué.

### Prompt 4 · Construcción de listas

```
Escribí tools/build_lead_list.py según la sección 3 del workflow.

Dos fases separadas.

  --phase empresas --icp b --limit 20
    Busca organizaciones en Apollo con los filtros del ICP.
    Crea una tarea por empresa en EMPRESAS del ICP correspondiente.
    Nombre de tarea: el nombre de la empresa.
    Escribe: Empresa, DOMINIO, Industria, Pais, Tamaño (colaboradores), Apollo ID,
    e ID con formato {ICP}-{correlativo de 4 dígitos}.
    Contexto de Empresa lleva la cabecera estructurada con SENAL, PLATAFORMA,
    DEVS_INTERNOS, CICLO, y debajo el contexto libre que genere Claude a partir
    de la descripción de Apollo.
    Status inicial: "por ser contactado", sin prioridad.

  --phase contactos --icp b
    Lee EMPRESAS con status "por ser contactado" Y prioridad urgent
    (eso significa aprobada por mí en la revisión manual).
    Por cada una busca contactos por título en Apollo.
    Crea tareas en CONTACTOS. Nombre: "{Empresa} · {Nombre del contacto}".
    Escribe: ID, Empresa, Correo, Telefono, Linkedin, Apollo ID.
    Contexto de la persona lleva cabecera con PERFIL y FUENTE.
    Prioridad según perfil: urgent decisor, high champion, normal validador.
    Status: "nuevo".
    Al terminar, la empresa pasa a status "en secuencia".

Apollo, puntos críticos:
- Llave en header X-Api-Key. En query string o body devuelve 422.
- Filtrá contact_email_status a verified y likely_to_engage ANTES de enriquecer.
  Cada enriquecimiento cuesta un crédito y los créditos son escasos.
- Deduplicá por Apollo ID contra las tareas existentes en ClickUp.
- Deduplicá también contra la lista negra de la sección 3.4 del workflow y
  contra la lista Clientes UDH (901105567813), por nombre y por dominio.

Codificá los descalificadores del workflow: si una empresa los cumple, se crea
igual pero con status "rechazado" y el motivo en la cabecera de contexto.

--dry-run obligatorio que imprima qué crearía sin tocar Apollo ni ClickUp.
```

Después de la fase empresas: **te sentás y revisás la lista.** Entrás al dominio de cada una y confirmás que tienen plataforma propia en producción. Las que sí, les ponés prioridad Urgent. Las que no, status rechazado. Ese paso no se automatiza y es donde se gana la calidad.

### Prompt 5 · Motor de cadencia

```
Escribí tools/enroll_sequence.py.

Lee CONTACTOS del ICP indicado con status "nuevo" y crea las 14 tareas de la
cadencia en la lista SECUENCIA del mismo ICP.

CADENCIA = [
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

Por cada tarea:
  name       = "U3 · {ICP}-{contactoID} · P{paso:02d} · {Canal} · {Nombre}"
  due_date   = fecha de enrolamiento + offset, saltando sábados y domingos
  status     = "draft"
  prioridad  = ninguna
  ID :       = el ID del contacto
  ID de correo : = "{ICP}-{contactoID}-P{paso:02d}"
  Steps secuencia : = el número de paso
  descripción = el objetivo del paso

Las tareas de LinkedIn y Llamada llevan el guion completo en la descripción.
Las de Correo nacen sin Asunto ni Cuerpo: los llena generate_emails.py.

Al terminar cada contacto: status "intentando", Fecha de Última Interacción hoy.

Flags: --icp a|b (requerido), --limit N (default 15, tope 25), --dry-run.
Si se pide más de 25, exigir que se escriba CONFIRMO.

Imprimí al final: contactos enrolados, tareas creadas, errores.
```

### Prompt 6 · Redacción

```
Escribí tools/generate_emails.py.

Busca tareas en SECUENCIA con:
  - nombre que contenga "· Correo ·"
  - status "draft"
  - Asunto : vacío
  - due_date vencido o dentro de --days-ahead (default 1)

Por cada una:
1. Parsea el nombre para sacar ICP, contacto ID y paso
2. Busca el contacto en CONTACTOS por el campo ID : y lee su prioridad (perfil),
   Correo, Linkedin, y la cabecera de Contexto de la persona :
3. Busca la empresa en EMPRESAS por Empresa: y lee la cabecera de
   Contexto de Empresa : (SENAL, PLATAFORMA, DEVS_INTERNOS, RADAR)
4. Llama a Claude con model claude-sonnet-4-6
5. Escribe Asunto : y Cuerpo del correo : en la tarea. Prioridad queda vacía.

El SYSTEM_PROMPT va literal de la sección 6 del workflow. No lo resumas.

Threading:
  paso 2  -> hilo nuevo A
  paso 5  -> hilo nuevo B
  paso 8  -> reply a B
  paso 11 -> reply a B
  paso 14 -> reply a A

CANDADO OBLIGATORIO: si el paso es 8, 11 o 14, verificá que la tarea padre tenga
Gmail thread ID poblado. Si está vacío, NO generes y dejá log. Sin este candado
el modelo escribe un pitch completo donde va un bump de dos oraciones. Es un bug
conocido y documentado del sistema del que partimos.

Si Claude devuelve subject = "SKIP", poné prioridad low y seguí. No inventes.

Que el fallo de una tarea no detenga el lote.
```

### Prompt 7 · Envío

**No lo escribas hasta resolver la sección 11.**

### Prompt 8 · Tablero

```
Escribí tools/system_status.py, tablero de una pantalla.

Por cada ICP:
- Empresas por status, y cuántas aprobadas pendientes de bajar contactos
- Contactos por status
- Tareas de SECUENCIA por canal (parseado del nombre) y por estado lógico
  (sin prioridad = sin revisar, urgent = aprobado, low = descartado,
   complete = ejecutado)
- Tareas vencidas sin ejecutar
- Correos enviados últimos 7 días
- Métrica de control: radares enviados, respuestas, llamadas agendadas

Flags: --icp a|b|ambos (default ambos), --last
```

### Prompt 9 · Radar

```
Escribí tools/radar.py: Radar de Exposición Digital a partir de un dominio.
Solo reconocimiento pasivo sobre información pública.

Chequeos:
1. Subdominios vía crt.sh (transparencia de certificados)
2. Higiene de correo: SPF, DKIM, DMARC. Ausencia o política débil
3. Certificados TLS: vigencia y vencimiento
4. Cabeceras de seguridad HTTP: HSTS, CSP, X-Frame-Options
5. Tecnologías y versiones detectables por cabeceras
6. Credenciales corporativas en filtraciones públicas conocidas

Nunca: escaneo de puertos, fuzzing, intentos de autenticación, explotación.
Se nombra el riesgo, jamás la forma de aprovecharlo.

Salida: .tmp/radar_{dominio}.md con semáforo priorizado, y el resumen ejecutivo
escrito en la cabecera de Contexto de Empresa : marcando RADAR con la fecha.

Objetivo: bajar de 30 minutos manuales a menos de 3 por prospecto.
```

---

## 6. System prompt de redacción

```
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
  u3tech.co
```

---

## 7. DNS del dominio emisor

Aplica en cualquiera de los dos caminos de la sección 11.

- **SPF:** `v=spf1 include:_spf.google.com ~all`
- **DKIM:** generar y publicar desde Google Workspace, Apps, Gmail, Autenticar correo
- **DMARC:** en `_dmarc.u3tech.info`, TXT con `v=DMARC1; p=none; rua=mailto:jose@u3tech.co`
- Landing mínima en el dominio que redirija a u3tech.co

Nota: `.info` carga peor reputación histórica que `.com` o `.io`. No es bloqueante pero pesa en el scoring. Si todavía se puede cambiar, conviene.

---

## 8. Cron

```cron
# Borradores, lunes a viernes 7:00
0 7 * * 1-5 cd ~/u3tech-outbound && venv/bin/python tools/generate_emails.py --days-ahead 1

# Tablero, lunes 8:00
0 8 * * 1 cd ~/u3tech-outbound && venv/bin/python tools/system_status.py
```

El bloque de envío depende de la sección 11.

---

## 9. Cowork como sala de control

Prompt guardado para la revisión diaria:

```
Traeme de ClickUp las tareas de las listas SECUENCIA (901114270238 y 901114301676)
cuyo nombre contenga "· Correo ·", con status draft, sin prioridad asignada,
y que tengan Asunto : escrito.
Mostrámelas una por una con el contexto de la empresa y del contacto.
Por cada una te digo: aprobar, cambiar (te indico qué) o descartar.
Aprobar = prioridad urgent. Descartar = prioridad low.
```

---

## 10. Errores conocidos

| Error | Causa | Prevención |
|---|---|---|
| Apollo devuelve 422 | Llave en query string o body | Header `X-Api-Key` |
| Dropdown de ClickUp queda vacío | Se pasó el nombre de la opción | UUID desde config.json |
| Campos personalizados no aparecen | Falta `include_custom_fields` | Siempre incluirlo |
| Seguimiento sale como pitch completo | Paso padre sin enviar al generar | Candado de Gmail thread ID |
| Token de Google sin scope | Scopes incompletos | Borrar `token.json` y reautenticar |
| Extensión de Chrome con errores fantasma | Content script zombie | Refrescar LinkedIn con Cmd R |
| Contactos duplicados entre ciclos | Falta dedup por Apollo ID | Cruzar antes de crear |

---

## 11. DECISIÓN ABIERTA: quién manda los correos

La descripción de la lista CONTACTOS dice, textual: *"Un prospecto que todavía no responde vive en Instantly, no aquí"* y *"Volumen de contactos, aperturas y respuestas: Instantly"*.

Eso contradice construir un `send_emails.py` propio sobre Gmail.

**Camino A. Instantly manda (recomendado).**
Instantly resuelve warmup automático, rotación de buzones y dominios, manejo de rebotes, detección de respuestas y reputación. La máquina de Claude genera la copia y la sube como variables por API. ClickUp arranca en la respuesta. Los pasos de LinkedIn y llamada siguen viviendo en SECUENCIA.
Ventaja: no hay tres semanas de warmup manual, no se quema ningún dominio, y coincide con lo que ya escribiste en tu propio manual.
Costo: unos 37 dólares al mes.
Cambio en el plan: `send_emails.py` se reemplaza por `push_to_instantly.py`, y los pasos 2, 5, 8, 11 y 14 salen de la cadencia de ClickUp.

**Camino B. Gmail propio.**
Control total, cero costo de herramienta, todo en un solo tablero. Pero implica escribir y mantener warmup, rotación, rebotes y detección de respuestas a mano, y arriesgar el dominio.

Recomendación: Camino A para correo, ClickUp para LinkedIn, llamadas y pipeline desde la respuesta.

---

## 12. Métrica de control

Una sola: **si el Radar de Exposición Digital convierte por encima del 15 por ciento a llamada, ahí está la máquina.**

Medición semanal: radares enviados, respuestas, llamadas agendadas.

Referencia del embudo de llamadas: 100 contactos producen unos 70 con teléfono, 50 que conectan, 37 que contestan y 2 reuniones. En Centroamérica, con la cobertura de Apollo, esperá menos de 70 con teléfono.

---

U3 TECH · u3tech.co
