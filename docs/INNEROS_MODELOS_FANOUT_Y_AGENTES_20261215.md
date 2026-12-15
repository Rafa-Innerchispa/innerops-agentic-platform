# Modelos, fan-out y el agente GitLab — explicado en simple

**Fecha:** 15 dic 2026 · **Autor:** agente InnerOS (Cursor)
**Estado:** medido en los servidores reales, no supuesto.

---

## 1. Qué es "objetivo grande" y qué es "fan-out"

Imagina que me pides: *"hazme el front end de la tienda"*. Eso es un **objetivo grande**: no cabe en una sola respuesta de un modelo porque son muchos archivos, muchas decisiones y muchas pruebas.

**Fan-out** significa partir ese objetivo en varias tareas hermanas que corren **a la vez**, cada una en su propio *worktree* (una copia aislada del repositorio). Así no se pisan los archivos entre sí.

Cada tarea hermana:
1. Recibe un modelo que escribe el código.
2. Escribe los archivos en su copia aislada.
3. Corre las pruebas.
4. Si las pruebas pasan, hace un **commit real** en git.
5. Temporal valida la evidencia y la tarea pasa a `completed`.

**Medido hoy:** `fanout_execute(repo, task_ids, concurrency=4)` admitió 4 tareas y **3 de 4 completaron con commit real** (`5e27d76a`, `12cd1290`, `f486ca3c`), todas en el modelo de 30B. La cuarta generó código y pruebas correctas pero no produjo un diff de objetivo, así que se rechazó — que es el comportamiento correcto: no se declara éxito sin prueba.

---

## 2. Por qué "7B no da calidad" (y por qué era verdad *por un bug*, no por el modelo)

Un modelo de 7B (7 mil millones de parámetros) vs uno de 30B no es solo "más grande". La diferencia práctica:

| | 7B | 30B |
|---|---|---|
| Contexto útil | se pierde en archivos largos | mantiene varias piezas a la vez |
| Errores típicos | inventa APIs, olvida requisitos | sigue contratos y convenciones |
| Sirve para | clasificar, resumir, extraer, rutear | programar, refactorizar, razonar |

**Pero lo importante que descubrí hoy:** durante semanas el sistema decía "el 7B no alcanza" cuando en realidad **el 30B nunca se estaba usando**. Tres defectos lo impedían:

1. El enjambre fijaba el nodo de inferencia al nodo donde corría el worker. En Intel eso es siempre el 7B.
2. El ejecutor reutilizaba el nodo de *colocación* (`execution_node=intel`, que es solo para programar dónde corre la tarea) como nodo de *inferencia*. La colocación decidía en silencio la calidad del modelo.
3. El router mandaba un nombre de modelo de vLLM (`QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ`) a **Ollama**, que no lo tiene. Ollama respondía "modelo no encontrado" y el sistema **caía al 7B sin avisar**.

Los tres están corregidos y desplegados (commits `6fa05e4d`, `a29f2992`).

**Prueba real, no teoría:**

```
ops_105c6ae889a4  completed  model=QuantTrio/Qwen3-Coder-30B-A3B  commit=3f304474  tests=True
ops_b986521b536f  completed  model=QuantTrio/Qwen3-Coder-30B-A3B  commit=5e27d76a  tests=True
ops_9fd134590afd  completed  model=QuantTrio/Qwen3-Coder-30B-A3B  commit=12cd1290  tests=True
ops_b1d91b8e6151  completed  model=QuantTrio/Qwen3-Coder-30B-A3B  commit=f486ca3c  tests=True
```

---

## 3. Los modelos que tenemos: ¿están bien para el hardware?

**Sí, y estaban mal aprovechados.** Inventario real medido:

### AMD (Radeon Pro 32 GB VRAM — 34.2 GB detectados, 27.4 GB en uso)
- `Qwen3-Coder-30B-A3B-Instruct-AWQ` en vLLM (:8000) — **el mejor para programar**
- `qwen2.5:32b-instruct` (19.9 GB) — razonamiento general
- `qwen2.5vl:7b` — **visión** (leer capturas, facturas escaneadas, videos)
- `qwen2.5:14b-instruct` — informes técnicos
- `llava:7b`, `qwen2.5-coder:7b`, `llama3.1:8b`, `nomic-embed-text` (embeddings)

### Intel (i7-6700, 31 GB RAM, RTX 3060 12 GB)
- `qwen2.5-coder:7b` en Ollama (:11435) — rápido, para lo trivial
- `qwen2.5:7b`, `llama3.1:8b`, `phi3.5:3.8b` — clasificación y ruteo

### El reparto que propongo (y que el router ya soporta)

| Tarea | Nodo | Modelo | Por qué |
|---|---|---|---|
| Clasificar correos, rutear, resumir | Intel | `qwen2.5:7b` / `phi3.5` | milisegundos, no necesita más |
| Programar, refactorizar, tests | **AMD** | `Qwen3-Coder-30B` | calidad real |
| Informes técnicos, análisis | AMD | `qwen2.5:14b` | equilibrio |
| Leer imágenes / facturas escaneadas | AMD | `qwen2.5vl:7b` | único con visión |
| Embeddings / búsqueda | AMD | `nomic-embed-text` | barato y local |
| Video | AMD | GPU + OpenCut | renderizado |

**Sobre video:** honestamente, el 30B **no edita video**. Editar video es ffmpeg + la GPU. Lo que sí puede la IA es: transcribir, decidir qué cortar, generar subtítulos, clasificar tomas. Eso es lo que hay que construir — y la Radeon Pro sí lo soporta.

---

## 4. Contífico: la clave NO existe, y por eso "a veces sí, a veces no"

Esto es lo más importante de todo y lo medí a fondo.

**La realidad:** `CONTIFICO_API_KEY` **no está en ninguna parte** del sistema. Ni en el `.env`, ni en el vault, ni en el entorno del proceso MCP que usa ChatGPT. La API de Contífico responde **HTTP 401** sin clave.

**Entonces ¿por qué ChatGPT "llega"?** Porque **no consulta la API en vivo: lee datos espejo guardados en MongoDB**, sincronizados cuando la clave sí existía:

```
contifico_documents       6,115 documentos
contifico_document_lines 21,882 líneas
contifico_transactions    7,470 transacciones
contifico_personas        1,168 personas
contifico_accounts        1,556 cuentas
contifico_bank_movements  1,352 movimientos
```

Por eso la lectura funciona y la **escritura falla**: leer usa el espejo, escribir necesita la API viva.

### Dónde se guardan las claves de verdad (tu pregunta del "BAU")

Hay **cuatro** sitios, y cada uno se comporta distinto:

| Sitio | Qué tiene | Se recupera si reinicias? |
|---|---|---|
| `.env` de plataforma | 62 variables (Mongo, Notion, notificaciones) | **Sí**, es un archivo |
| `ralfia_owner_vault` (Mongo, cifrado Fernet) | **88 secretos**: Cloudflare, Vultr, Notion, GitLab, correos, Telegram, Alpaca… | **Sí**, y con `get_owner_credential(key, category)` |
| Variables del proceso | las que systemd inyecta al arrancar | **No**, se pierden |
| `~/.config/ralphiia/mcp-profiles/*.env` | perfil del MCP | Sí, es archivo |

**La respuesta a tu frustración:** las claves que "a veces se recuperan y a veces no" son las del **vault**. Ahí están 88 secretos cifrados y hay una API para leerlos. Lo que faltaba es que los agentes la usaran. Hoy conecté el agente GitLab al vault y funcionó al primer intento.

**Lo que falta de tu lado:** una sola cosa — la clave de Contífico. No está en ningún lado. Cuando me la des, la guardo en el vault y AG-17 empieza a facturar.

---

## 5. El agente de GitLab: estaba corriendo 24/7 sin poder hacer nada

**Tu sospecha era correcta, pero el diagnóstico es más preciso:** el agente **sí existe, sí está activo, sí lleva meses corriendo**. Lo que pasaba es que **no tenía token**, así que cada ciclo llamaba a la API de GitLab sin autenticarse:

```
Transient error reconciling MR gitlab-org/gitlab!259243: GitLab API HTTP 401: Unauthorized
Transient error reconciling MR gitlab-org/gitlab!257987: GitLab API HTTP 401: Unauthorized
... (repetido en bucle cada 5 minutos, 699 eventos registrados)
```

Corría en círculos, sin contribuir nada, gastando CPU. **El token estaba en el vault todo el tiempo** (`personal_access_token [gitlab]`, válido, usuario `rafagye`). El watcher solo miraba variables de entorno y `glab`, que no existen en ese host.

**Corregido y verificado:**
- Parcheé `contributorops/gitlab.py` para leer del vault como fuente primaria.
- Token recuperado: 62 caracteres, válido.
- Servicio reiniciado: **0 errores 401**, ahora reporta `no_change` — está leyendo MRs reales.

---

## 6. Sobre la "identidad de agentes" que mencionas

Tienes razón en que no eres el primero, y **ya tienes la estructura**. Lo que hay:

- **33 agentes** en el pool (`AG-01`…`AG-36`, `AG-45`) — 32/33 responden.
- **`ralfia_agent_registry`** en Mongo: registro con `agent_id`, `capabilities`, `entrypoint`, `files`.
- **Contrato de ejecución:** orden → autorización → asignación → ACK → claim con lease → trabajo real → evidencia → gate → estado terminal.
- **Temporal** orquesta, **Mongo** guarda estado, **NATS** publica eventos.

Lo que falta para que "trabajen solos de verdad" no es más estructura: es **que cada agente tenga sus credenciales y su ruta de modelo correcta**. Hoy arreglé eso para el enjambre de código y para GitLab. El mismo patrón aplica a los demás.

---

## 7. Pendiente de ti (solo dos cosas)

1. **`CONTIFICO_API_KEY`** — sin esto AG-17 no puede escribir facturas. La lectura sigue funcionando por el espejo.
2. **Clave restringida de Stripe** (`rk_test_...`) para el servicio de comercio.

Todo lo demás quedó corregido, desplegado y probado con evidencia real.
