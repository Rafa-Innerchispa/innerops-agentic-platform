# InnerOS Appliance — réplica desde cero (turn-key)

**Producto:** nodo de inferencia + coordinación InnerOS, replicable desde servidor limpio.
**Base soportada:** Ubuntu 24.04 LTS (kernel HWE). **Sin ROCm en el host:** todo el stack GPU corre en contenedores.

Este documento es la fuente de verdad para entregar el appliance a un cliente:
qué se instala, qué puertos se exponen, dónde viven los pesos, cómo se cambian
las claves, cómo se verifica que quedó bien y cómo se opera el turno de GPU.

---

## 1. Topología de referencia

| Rol | Hardware de referencia | Servicios |
|-----|------------------------|-----------|
| **`amd`** | AMD Radeon AI PRO R9700 (34.2 GB, `gfx1201`), ≥ 32 GB RAM, ≥ 250 GB libres | vLLM 30B (contenedor ROCm, `:8000`), ComfyUI/Wan2.1 (contenedor ROCm, `:8188`), Ollama solo embeddings (`:11434`), Commerce API opcional (`127.0.0.1:8168`) |
| **`intel`** | NVIDIA RTX 3060 12 GB (o superior), 32 GB RAM | MongoDB (`127.0.0.1:27017`), Qdrant (`:6333`), Temporal (`:7233`), NATS (`:4222`), Ollama relevo `qwen2.5-coder:7b` (`:11434`), MCP (`:8102`), FastAPI/health + broker de navegador (`:8101`), Playwright AG-55 |

La GPU **no se comparte** entre vLLM (31.4 GB) y ComfyUI (28 GB): el
`gpu_switch.py` para uno antes de arrancar el otro, verifica la VRAM libre real
por sysfs y nunca deja la tarjeta en un estado intermedio sin servicio.

---

## 2. Instalación en 4 pasos (servidor limpio)

```bash
# 1. Copiar el repo al servidor (o clonar) y entrar a platform/deploy
git clone https://github.com/rafa-innerchispa/innerops-agentic-platform.git
cd innerops-agentic-platform/platform/deploy

# 2. Bootstrap según rol (idempotente; se puede repetir)
sudo bash bootstrap_appliance_node.sh --role amd   --lan-ip 192.168.1.5
#   o
sudo bash bootstrap_appliance_node.sh --role intel --lan-ip 192.168.1.4

# 3. Editar el .env creado y poner las API keys del cliente
sudo -u $USER nano /home/$USER/inneros/inneros_core/platform/.env

# 4. Verificar
curl -s http://127.0.0.1:8000/v1/models        # AMD: vLLM
curl -s http://127.0.0.1:8102/health           # Intel: MCP
curl -s http://127.0.0.1:8101/status           # Intel: FastAPI + browser broker
```

Opciones del bootstrap:

- `--dry-run` muestra todo sin aplicar cambios.
- `--skip-docker` / `--skip-pull` para redes lentas o imágenes ya presentes.
- `--repo` / `--ref` para desplegar una rama/tag concreta del repo.
- `--user` si el usuario del appliance no es el que invoca `sudo`.

El script crea:

- `/home/<user>/inneros/inneros_core/platform/` (runtime pinneado por SHA)
- `/home/<user>/inneros/inneros_core/var/local_models/` (pesos vLLM)
- `/home/<user>/inneros/inneros_core/var/video_studio/ComfyUI/models/` (pesos Wan2.1)
- `/home/<user>/data/ralfia/` (estado del switcher, relevo, evidencia de navegador)
- `/home/<user>/.config/ralfia/vault.key` (clave maestra del Owner Vault, `0600`)

---

## 3. Configuración y claves

La plantilla completa es **`platform/deploy/env/appliance.template.env`**.
Regla: **ningún secreto real vive en git**. El cliente rellena solo sus claves
en `.env` (`0600`) o las guarda cifradas en el Owner Vault
(`owner_vault_store_secret`) y el runtime las resuelve por nombre.

### 3.1 Claves externas opcionales (el cliente usa las que tenga)

| Proveedor | Variables | Notas |
|-----------|-----------|-------|
| Google Gemini | `GOOGLE_API_KEY`, `GEMINI_API_KEY` | Prefijo típico `AQ...` / `AIzaSy...` |
| OpenAI / ChatGPT | `OPENAI_API_KEY`, `OPENAI_MODEL` | Pay-as-you-go → protegido por `paid_api_guard` |
| Anthropic | `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | Pay-as-you-go → protegido |
| Nebius | `NEBIUS_API_KEY`, `NEBIUS_BASE_URL` | Pay-as-you-go → protegido |
| Fireworks / Nexus | `FIREWORKS_API_KEY` | Pay-as-you-go → protegido |
| DeepSeek / OpenRouter / AIMLAPI | `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY`, `AIMLAPI_API_KEY` | Opcionales |

**Guard de gasto (`paid_api_guard.py`)** — fail-closed:

- Si un proveedor no tiene presupuesto configurado, **no se gasta**.
- Presupuestos diarios/mensuales y tope de llamadas por día
  (`INNEROS_PAID_DAILY_USD_<PROV>`, `INNEROS_PAID_MONTHLY_USD_<PROV>`,
  `INNEROS_PAID_DAILY_CALLS_<PROV>`).
- Kill switch instantáneo: `INNEROS_PAID_API_GLOBAL_KILL_SWITCH=1`.
- Ledger auditable en Mongo (`paid_api_budget_ledger`).

### 3.2 Stripe (Commerce API)

Las credenciales se resuelven **primero desde Owner Vault** (categoría
`stripe`) y, si no existen, desde `STRIPE_*` en el `.env`:

| Entorno | Secret key en vault | Webhook en vault | Regla |
|---------|---------------------|------------------|-------|
| `test` | `test_secret_key` o `nexus_commerce_test_secret_key` | `test_webhook_secret` o `nexus_commerce_test_webhook_secret` | Basta la secret key restringida (`rk_test_...`); el webhook falla cerrado (`invalid_webhook`) mientras no haya signing secret |
| `live` | `live_secret_key` | `live_webhook_secret` | Se exigen **ambos**; sin signing secret no se cobra |

Notas de diseño:

- En `test` la secret key restringida (`nexus_commerce_test_secret_key`, 6
  permisos) se descifra en proceso en el venv de commerce
  (`pymongo` + `cryptography` instalados) sin archivos planos temporales.
- El nodo AMD corre Commerce en `INNEROS_COMMERCE_ROLE=backup_readonly` y
  `INNEROS_COMMERCE_WRITE_ENABLED=false`: toda mutación devuelve `503`. El
  nodo que escribe (`primary`) es el único que debe habilitar escritura.
- `INNEROS_COMMERCE_LAB_DEMO=true` solo para pruebas con catálogo demo;
  en producción debe quedar `false` y usarse el catálogo aprobado
  (`catalog_approved.json`).

### 3.3 Owner Vault (secretos cifrados en reposo)

- Colección Mongo: `ralfia_owner_vault` (Fernet simétrico).
- Clave maestra: `/home/<user>/.config/ralfia/vault.key` (`0600`).
- Si ya hay secretos cifrados y falta la clave, el runtime **aborta**
  (`owner_vault_master_key_missing`) en vez de generar una nueva clave que
  dejaría todo ilegible.
- Respaldar la clave fuera del servidor. Perderla = perder los secretos
  cifrados.

---

## 4. Puertos y red

| Puerto | Nodo | Servicio | Exposición |
|--------|------|----------|------------|
| `8000` | AMD | vLLM OpenAI-compatible (`Qwen3-Coder-30B-A3B-Instruct-AWQ`) | LAN / Tailscale |
| `8188` | AMD | ComfyUI (video Wan2.1) | LAN / Tailscale |
| `11434` | Intel (y AMD embeddings) | Ollama | loopback |
| `27017` | Intel | MongoDB | loopback / LAN confiable |
| `6333` | Intel | Qdrant | loopback |
| `7233` | Intel | Temporal | loopback |
| `4222` | Intel | NATS | loopback |
| `8101` | Intel | FastAPI health + editorial + broker de sesiones de navegador | LAN / Tailscale |
| `8102` | Intel | MCP Streamable HTTP | LAN / Tailscale / túnel con auth |
| `8168` | AMD/Intel | Commerce API | **solo `127.0.0.1`** detrás de Tailscale serve/nginx |
| `8188` | AMD | ComfyUI | LAN / Tailscale |

Seguridad mínima:

- No exponer `8168` a Internet; usar `tailscale serve` o reverse proxy con TLS.
- El MCP público debe ir detrás de OAuth (`OAUTH_ISSUER`, `OAUTH_MCP_RESOURCE`).
- El broker de navegador (`browser_session_broker`) genera URLs con token
  efímero y TTL (`BROWSER_SESSION_TTL_SECONDS`); no persiste credenciales.

---

## 5. Operación del turno de GPU (AMD)

El switcher vive en `platform/deploy/amd/gpu_switch.py` y corre como unidad de
usuario `inneros-gpu-scheduler.service` (instalada por
`deploy/amd/install-gpu-scheduler.sh`).

```bash
SW=/home/$USER/inneros/inneros_core/platform/deploy/amd/gpu_switch.py
PY=/home/$USER/inneros/inneros_core/platform/venv/bin/python3

$PY $SW status                       # modo activo, salud, VRAM libre, trabajos en cola
$PY $SW pin video --hours 2          # forzar modo video (p. ej. para generar)
$PY $SW pin chat --hours 2           # volver a vLLM 30B
$PY $SW switch idle                  # liberar GPU
```

- **Modos:** `chat` (vLLM 30B, ~31.4 GB VRAM), `video` (ComfyUI Wan2.1, ~28 GB), `idle` (0 GB).
- **Horario por defecto:** chat 07:00–23:00, video 23:00–07:00
  (`/home/<user>/data/ralfia/gpu-schedule.json`, editable).
- **Protección de trabajos:** antes de cambiar de modo consulta `/queue` de
  ComfyUI y drena renders activos hasta `INNEROS_GPU_DRAIN_WAIT_S` (60 s);
  con `--force` guarda checkpoints en `gpu-interrupted-jobs.json` y los
  re-encola al volver a `video`.
- **Lock atómico:** `_SwitchLock` con PID y TTL de 1 h evita dos switches
  concurrentes.
- **Imagen vLLM:** el default del compose es la última imagen validada en disco
  (`rocm10.1.0...vllm-0.29.0`). La 10.2 (`vllm-0.32.0`) se probó y dio OOM al
  cargar pesos en 34.2 GB con los parámetros actuales; se activa solo tras
  `docker pull` verificado y ajuste de VRAM, poniendo `VLLM_IMAGE` en `.env`.
- **Imagen video:** `rocm/pytorch:rocm10.2.0...` con instalación de ComfyUI en
  el primer arranque (requiere `git`, `ffmpeg`, `python3`; el compose ya los
  instala y usa `python3 main.py`).

---

## 6. Relevo Intel (cuando AMD está en video)

- `inneros-warm-models.service` (oneshot al boot) precarga
  `qwen2.5-coder:7b` en Ollama con `keep_alive=24h`: la primera generación en
  frío tardaba ~109 s; precargado responde 0.30–0.41 s.
- `inneros-inference-relief.service` sondea el estado del AMD cada 15 s y
  escribe `/home/<user>/data/ralfia/relief-state.json` con
  `routing_hint: usar_intel_relevo` cuando el AMD no está en `chat`.
- Los agentes leen ese archivo para enrutar al 7B local en lugar de encolarse.

---

## 7. Navegador local (AG-55, Playwright) — sin créditos externos

Dos modos, ambos allowlist estricta (sin wildcards; IPs privadas bloqueadas
salvo `192.168.3.0/24` Bellini):

1. **Automatización headless** — `agent_browser_run_task` (MCP) o
   `ag55_browser_ops_agent.agent_browser_run_task(...)`:
   `navigate | screenshot | fill_form | click | extract`, con `dry_run=True`
   por defecto. Evidencia (capturas) en
   `/home/<user>/data/ralfia/browser_ops/evidence/`.
2. **Sesión humana asistida** — `browser_session_start` (MCP) o
   `POST :8101/browser/api/session/start` con `{"url": "..."}`:
   devuelve `user_lan_url` (`http://<LAN>:8101/browser/session/<id>?token=...`)
   para ver/operar el navegador desde Windows (útil para MFA/CAPTCHA).
   Acciones: `navigate`, `click` (x,y), `type`, `press`, `wait`, `screenshot`.

Perfil MCP dedicado: **`browser_ops`** (9 herramientas, sin inflar el catálogo
compacto de ChatGPT).

---

## 8. Backups y recuperación

- **Mongo completo AMD → Intel:** archivo gzip (~1.3 GB, 355 colecciones,
  1.9 M documentos) con `mongodump --gzip --archive`. Restauración aislada
  verificada con `mongorestore --nsFrom="pcdoctor_swarm.*" --nsTo="pcdoctor_swarm_drill_<TS>.*"`,
  conteo de colecciones/documentos y `dropDatabase` del drill sin tocar la BD viva.
- **Commerce SQLite:** `deploy-commerce-api/scripts/backup_commerce_db.sh`
  (backup online + SHA-256 + retención) y `restore_commerce_db.sh` (restaura
  verificada con snapshot previo).
- **Owner Vault:** respaldo diario de `vault.key` (timer) + copia offline.

---

## 9. Checklist de aceptación (cliente)

- [ ] `curl -s :8000/v1/models` devuelve el modelo vLLM (AMD en `chat`).
- [ ] `gpu_switch.py status` muestra `salud.chat=true` y VRAM usada ~31 GB.
- [ ] `gpu_switch.py pin video --hours 1` levanta ComfyUI (`:8188/object_info` OK)
      y `video_t2v_smoke.py` produce un `.mp4` > 0 bytes.
- [ ] Mientras AMD está en video, `relief-state.json` marca `usar_intel_relevo`
      y Ollama Intel responde < 1 s en caliente.
- [ ] `gpu_switch.py pin chat --hours 1` devuelve el 30B y responde inferencia.
- [ ] Intel: `:8102/health` OK, Mongo up, `:8101/status` OK.
- [ ] `agent_browser_run_task("screenshot", "https://github.com", dry_run=False)`
      devuelve `ok=true` y guarda PNG; dominio no listado devuelve
      `domain_not_allowlisted`.
- [ ] Commerce `readyz` OK; `stripe_credentials("test")` resuelve `rk_test_...`
      desde vault; `live` sin webhook devuelve `None`.
- [ ] `paid_api_guard` bloquea proveedor sin presupuesto y con kill switch=1.
- [ ] Ningún secreto aparece en `git status`, logs ni `/tmp`.
