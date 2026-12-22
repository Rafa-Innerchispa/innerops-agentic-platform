# Handoff único local — InnerChispa Commerce / Nexus / Stripe

Actualizado el 16 de diciembre de 2026, America/Guayaquil.
Este archivo consolida el handoff de Cursor y las entregas de ChatGPT/Codex.
Se puede empezar desde Windows sin abrir Notion ni recuperar el chat anterior.
No contiene secretos. Los SHA de despliegue históricos no certifican el estado
que otro agente haya publicado después.

## 1. Entrada del nuevo chat y división de trabajo

**Workspace obligatorio:**
`C:\Users\hrlg\cursor anson\innerops-agentic-platform`

**Archivo de arranque:**
`C:\Users\hrlg\cursor anson\innerops-agentic-platform\docs\INNEROS_CODEX_COMMERCE_HANDOFF_20261216.md`

- El propietario quiere usar Nexus desde el agente/IDE que ejecuta herramientas
  localmente en esta máquina Windows. No lanzar un runner cloud/headless nuevo.
  El modelo concreto lo selecciona Rafael; no modificar su configuración.
- Carril Commerce de este chat: catálogo, páginas, panel, cotización, checkout,
  pedidos, Stripe y pruebas locales/staging.
- Carril separado de Cursor: coordinación InnerOS, ntfy/claim, DMX/luces,
  MCP y hardening de servidores. Su documento es
  `docs/INNEROS_NEXT_CHAT_HANDOFF_20261216.md`; su CAPA A NO es el backlog de
  Commerce. No reclamar ni duplicar sus tareas.
- No tocar los archivos de coordinación/DMX ni reiniciar servicios del servidor.
  Consultas de solo lectura y bootstrap no autorizan reparaciones en ese carril.
- Desarrollo local NO significa que la tienda pública deba depender de Windows,
  AMD o Intel encendidos. La ejecución comercial objetivo sigue siendo cloud.

**Prohibiciones del propietario:**

- No afectar Baires ni sus precios, contratos, datos, hardware o core.
- No publicar un main antiguo sobre la versión web que funciona.
- No resetear, limpiar, sobrescribir o commitear cambios ajenos.
- No hacer push a main, merge, deploy productivo, cambios DNS/TLS/firewall
  ni activación comercial sin autorización explícita para esa acción.
- No habilitar cobros reales, inventar tarifas ni activar todos los SKU.
- No escribir secretos en chat, Notion, Git, HTML/JS, logs o argv.

## 2. Paso 0: resultado ejecutado en este cierre

El 16 de diciembre se leyó el archivo original por ruta absoluta y se utilizó
este repo como directorio de trabajo. Se leyeron AGENTS.md y los seis documentos
de arranque/comercio, además de continuidad, ledger y atestación indicados.

### Estado local observado

- Rama `main`, HEAD local `f46dd63ceda1d59e0564aef795e6f5ae133bbea5`.
- `git status` indicaba `main...origin/main`; NO se hizo fetch/pull, por lo que
  esto no certifica que origin/main almacenado sea el remoto más reciente.
- El árbol ya estaba sucio por trabajo de Cursor: ag55/ag56/ag59, catálogos de
  agentes, runners, claim/executor y tests de coordinación, además de scripts
  de diagnóstico y dos handoffs sin trackear. No se modificaron.
- El único documento de ese conjunto editado para esta solicitud es ESTE archivo,
  que ya existía sin trackear. No se hicieron cambios de aplicación.

### Pruebas actuales del checkout Windows

**98 passed, 1 warning, 10.86 s, exit code 0.**
Incluye los 12 archivos `test_commerce*.py` y
`test_stripe_owner_vault_broker.py`.

Evidencia local: `outputs/commerce-handoff-20261216/pytest.xml`.
Se usó el Python ya existente:
`C:\Users\hrlg\Documents\Codex\2026-09-18\est\work\catalog-quotes\venv\Scripts\python.exe`.

Hubo un primer intento con 55 passed y 43 errores de fixture porque faltaba el
padre del directorio temporal. Se creó el padre y se repitió toda la suite.
No se corrigió código para ocultar ese fallo de preparación. El warning final
es de deprecación Starlette/httpx, no un fallo del flujo de pago.
Pruebas unitarias verdes NO son Checkout real, email nuevo ni deploy.

### Continuidad MCP consultada, sin crear tareas

- `agent.context.bootstrap.v1`, agent_id `codex`, repo
  `Rafa-Innerchispa/innerops-agentic-platform`.
- Ejecución `exec_4327bba473d4`, revisión 73316.
- El registry devolvió HEAD `3396338fe11f522e3a0256a5a91448051ee6d293`,
  diferente del checkout Windows. No se intentó igualarlos.
- Mensajes Codex consultados en solo lectura: `exec_6c6bff8dbc26`.
- Mensaje relevante nuevo de Cursor: `msg_b69a6d6e7e373909`, 15 de diciembre.
  Reporta broker Stripe integrado, clave resuelta en AMD, webhook vacío,
  live no disponible y backup AMD readonly. Es evidencia reportada por Cursor,
  no nueva prueba independiente de sus procesos en este cierre.
- No se creó, reclamó, despachó o relanzó ninguna OPS.

### Credenciales comprobadas sin revelar valores

- En el proceso Windows no estaban las variables Stripe test/live,
  `INNEROS_STRIPE_TEST_KEY_REF` ni `CONTIFICO_API_KEY`.
  Esto no prueba ausencia en otros procesos, nodos o Vault.
- Consulta solo de metadatos a Owner Vault AMD:
  `nexus_commerce_test_secret_key` PRESENTE, environment `test`;
  `test_secret_key`, `test_webhook_secret` y
  `nexus_commerce_test_webhook_secret` NO encontradas.
- No se imprimió ni copió el secreto para ejecutar la suite local.

## 3. Qué está terminado y NO hay que rehacer

### Catálogo y páginas de producto

La experiencia acordada es:
**entender el producto -> interesarse -> pedir cotización o comprar una oferta
autorizada**. No empezar con un configurador técnico sin explicación.
Reutilizar las páginas existentes y conservar ES/EN y marca de origen.

- Ocho familias principales: Second Brain, Access One, InnerOS Connect
  (también llamado Inner Ops Connect en conversaciones), Mini Cloud,
  CreatorCore, Web Factory, Local AI y AI Business Academy.
- Dos categorías complementarias: PC Doctor/equipos/instalación/servicios y
  Hosting & Domains. La expresión histórica "diez familias" se concretó así.
- Second Brain y Access One son productos estrella; deben destacar.
- Aproximadamente 238 SKU técnicos no equivalen a 238 ofertas o precios aprobados.
- Second Brain conserva `/second-brain/`; Access One usa
  `/commerce/access-one.html`; el catálogo común es `/commerce/catalog.html`.
- Entradas Productos/Products desde InnerChispa, PCDoctor.ai y CreatorCore,
  con atribución `brand=innerchispa|pcdoctor|creatorcore`.
- Fichas comprensibles, orientación para indecisos, enlaces al contenido existente
  y formularios sencillos. No obligar al comprador a conocer SKU.

### Panel de precios y publicación

Panel entregado:
`https://accessone.innerchispa.us/api/commerce/admin/panel/`.

- Borradores, alcance, precios únicos/mensuales/anuales, marcas, publicación,
  cotización, pedidos y flags Stripe separados.
- Revisiones persistentes, historial y control de concurrencia.
- Cambiar futuras ofertas sin reconstruir HTML. No reescribir pedidos anteriores.
- Sesión 30 min, cookie Secure/HttpOnly/SameSite=Strict, origen y CSRF.
- Referencia Vault administrativa: categoría `commerce`,
  clave `catalog_admin_token`. No publicarla ni mezclarla con tokens buyer/ops.
- Cambios comerciales limitados al tenant `storefront`, no al contrato Baires.
- Preparar un precio mensual en el panel NO significa implementar recurrencia.

### Cotizaciones persistentes

- `POST /api/commerce/inquiries`; tabla `storefront_inquiries`.
- Nombre, email, necesidad y consentimiento sin premarcar; empresa/ubicación
  opcionales. Incluye producto, marca, idioma y UUID idempotente.
- Referencia `ICQ-YYYYMMDD-HEX10` solo después de commit en SQLite.
- Reintentos sin duplicar; fallos conservan texto; no PII en browser storage.
- Bandeja privada "Ver solicitudes recibidas"; respuesta comercial manual.
- Confirmar recepción no equivale a precio aceptado, pago o respuesta del dueño.

### Avisos automáticos: SÍ terminados

- Worker dedicado `inquiry_notices.py`; cola durable, lease, Message-ID estable,
  backoff y límite de intentos.
- SMTP2GO, puerto 587, STARTTLS y certificado verificado.
- Remitente `commerce@innerchispa.us`, destinatario dueño `info@innerchispa.us`,
  Reply-To del solicitante. No hay confirmaciones automáticas al cliente.
- Credencial Vault categoría `smtp2go`,
  clave `innerchispa_commerce_smtp_password`.
- Tres eventos `delivered` reales verificados por proveedor, uno por marca.
  Los registros QA fueron retirados. No reenviar o limpiar esos casos otra vez.
- Panel muestra estado y heartbeat. `sent` no significa leído o respondido.
- Resultado SMTP ambiguo queda `uncertain`; no reenviar ciegamente.
- No drenar la cola heredada de links/pagos como parte de estos avisos.

### Diseño y animación: SÍ publicados

- Menús comunes, Tienda visible, idiomas, pie, políticas y consentimiento
  armonizados en 96 páginas normales y seis rutas antiguas.
- Portada simplificada; Second Brain y Access One destacados.
- Nueva chispa de cristal/memoria/IA en
  `deploy/innerchispa-site/scene/scene-art.webp`; procedencia en
  `deploy/innerchispa-site/ART-PROVENANCE.json`.
- Three.js con animación por zonas/shader sobre imagen, no objetos 3D separados.
  NO se demostró recuperar la animación antigua.
- Pausa, reduced motion, offscreen/background y fallback estático.
- Conservar estilo sobrio/premium, coherencia y formularios existentes.
  No rediseñar la tienda otra vez para conectar Stripe.

## 4. Stripe: estado exacto y acceso seguro para Nexus

### Clave YA creada y guardada

Cuenta `innerchispa.us`, `acct_1UiGzYEcRognqHZB`.
Clave exclusiva de pruebas `nexus-commerce-test`, prefijo `rk_test_`,
estado Dashboard `Limited`.

```text
Owner Vault category: stripe
Owner Vault key: nexus_commerce_test_secret_key
Vault ID: cred_stripe_nexus_commerce_test_secret_key
```

No pedir otra clave a Rafael ni pegarla en el nuevo chat.
Guardado cifrado y recuperación exacta se verificaron en AMD e Intel el día 15.
La existencia por metadatos volvió a comprobarse en AMD en este Paso 0.

Permisos exactos:

| Recurso | Permiso |
| --- | --- |
| Checkout Sessions | Write |
| Payment Links | Write |
| Payment Intents | Read |
| Products | Read |
| Prices | Read |
| Webhook Endpoints / Event Destinations | Read |

Se probaron seis consultas GET en Stripe test. No se crearon sesiones ni links
de pago durante el aprovisionamiento. No tiene Account read, Webhook write,
Refund write o Subscription write.

### Broker YA actualizado por Cursor

El código local `platform/inneros_commerce/credentials.py` reconoce:

- Test API key: override `INNEROS_STRIPE_TEST_KEY_REF`, después
  `test_secret_key`, después `nexus_commerce_test_secret_key`.
- Test webhook: `test_webhook_secret` o `nexus_commerce_test_webhook_secret`.
- Test puede devolver credencial sin webhook, pero la verificación del webhook
  debe fallar cerrada si falta el signing secret.
- Live exige clave y webhook. No interpretar checkout test disponible como
  webhook o live configurados.
- `EnvCredentialBroker` usa **`STRIPE_TEST_SECRET_KEY`** y
  **`STRIPE_TEST_WEBHOOK_SECRET`** (o prefijo LIVE). La arquitectura antigua
  menciona otro orden de palabras; manda el código actual.
- Se puede fijar `INNEROS_STRIPE_TEST_KEY_REF=nexus_commerce_test_secret_key`
  en un entorno de pruebas autorizado para evitar elegir otra clave histórica.

Este avance está presente en Windows y en el reporte de Cursor
`msg_b69a6d6e7e373909` (commit reportado `896418e9`).
No implementarlo una segunda vez.

### Recuperación desde un proceso autorizado del host

AMD: alias SSH `ralfiia-amd`, Python
`/home/rlopez/projects/raphiia-openai/venv/bin/python3`.
Intel: alias `ralphiia`, Python
`/home/rlopez/inneros/inneros_core/platform/venv/bin/python3`.

```python
import sys
sys.path.insert(0, "/home/rlopez/inneros/inneros_core/platform")
from inneros_core_runtime import owner_vault

row = owner_vault.get_owner_credential(
    "nexus_commerce_test_secret_key",
    category="stripe", reveal=True, actor="RAFAEL",
)
if not row.get("ok") or not row.get("secret", "").startswith("rk_test_"):
    raise RuntimeError("Restricted test credential unavailable")
api_key = row["secret"]
# Solo uso en memoria o entrega por canal privado al proceso de staging.
# Nunca print(row), print(api_key), env dumps, Git o argv.
```

Comprobar `ok` y `secret`; un diccionario con `ok=false` también es truthy.
El permiso del propietario es para esta credencial sandbox, no para extraer
otros secretos. No importar secretos al frontend ni a un `.env` versionado.
No asumir que el proceso Windows tiene acceso local al Vault remoto.

### Webhook y pruebas pendientes REALES

- El 16 de diciembre NO se encontraron las dos referencias test de `whsec_`.
  No se han creado aquí el endpoint ni su signing secret.
- URL propuesta por Nexus:
  `https://commerce.innerchispa.us/api/commerce/stripe/webhook/test`.
- Alternativa local: `http://127.0.0.1:8168/api/commerce/stripe/webhook/test`.
- El host público entregado anteriormente era `accessone.innerchispa.us`.
  No asumir que el nuevo DNS/proxy/TLS existe o es equivalente; verificar
  sin modificar DNS ni crear endpoints duplicados.
- Esta clave solo tiene lectura de webhooks. Registrar endpoint es un paso
  independiente; no ampliar privilegios por comodidad.
- Operaciones declaradas: crear Checkout, crear Payment Link y recuperar sesión.
- Código local confirmado: `checkout.session.completed`, `charge.refunded`,
  `charge.dispute.created`. No volver a decir que refunds/disputes no existen.
- Revisar idempotencia: el código local aún registra webhook "received" antes
  de procesarlo. Probar fallo transitorio y reentrega para detectar pérdida.
- El proveedor local aún usa `stripe.api_key` global. Revisar aislamiento
  test/live por cliente/operación; no declararlo ya corregido.
- Revisar Payment Link con `price_data` anidado y eventos de pago asíncrono.
  Son puntos de revisión, no fallos reproducidos por este Paso 0.
- Hosted Checkout: tarjeta siempre en Stripe. Redirect de éxito no prueba pago.
- Oferta piloto técnica aislada; prueba de firma, duplicados, errores,
  persistencia, entitlement y atribución desde las tres webs.
- Recurrencia no certificada: Access One mensual necesita suscripciones,
  renovaciones, fallos y cancelaciones, no un precio mensual de pago único.
- No hay tarifa general de Access One aprobada: depende de instalación,
  personas/residentes, departamentos, accesos y servicios/espacios.

Mensajes ya enviados a `cursor/INBOX.md`, correlación
`STRIPE-NEXUS-HANDOFF-20261215`:
`msg_19787d303ffec2a1` y `msg_d49ce56e2a4cb356`.
Consultar antes de repetir instrucciones. Cursor ya reportó el broker operativo;
no quedó únicamente en un mensaje sin implementación.

## 5. Vultr: IP dinámica YA resuelta para la API

La antigua petición de allowlist `191.99.40.29` quedó superada para API Vultr.
No volver a pedir al propietario que autorice cada IP doméstica.

- Salida fija existente `45.32.171.62`; puente SSH AMD/Intel.
- Usuario `inneros-vultr-api`, restringido, comando forzado; sin shell ni
  reenvío de puertos. NO sirve de usuario de despliegue.
- Módulo `platform/inneros_core_runtime/vultr_api_transport.py`.
- Config privada en ambos nodos:
  `/home/rlopez/.config/inneros/vultr-api-transport.json`, modo 0600.
- Clave SSH dedicada `/home/rlopez/.ssh/inneros_vultr_api_bridge_ed25519`.
  Token desde Vault por stdin cifrado; no copiar secretos a Windows.
- PR 394, merge `707126a916d3d37097d26b9fdf58447781071b70`;
  verificado después del fleet sync. No parchear runtime a mano otra vez.
- Última consulta independiente del día 15:
  `cloud.provider.status.v1`, parameters `{"provider":"vultr"}`,
  `exec_52c485bcdbbb`, resultado `active`.
- No se amplió firewall/allowlist ni se compró otra VM.
- Esta solución NO resuelve por sí sola el panel web Vultr/MFA/Cloudflare,
  ni el WAF de cPanel UAPI. Son accesos distintos.
- El futuro chat Commerce no debe reparar coordinación/servidores bajo este
  pretexto. Si la ruta dejó de funcionar, documentar el bloqueo y coordinar
  con su responsable, sin restaurar configuraciones antiguas.

## 6. Despliegue y preservación: último estado probado, NO redeploy

URLs entregadas:

- `https://www.innerchispa.us/commerce/`
- `https://www.innerchispa.us/commerce/catalog.html?brand=innerchispa`
- Misma ruta con `brand=pcdoctor` o `brand=creatorcore`.
- API/panel histórico en `https://accessone.innerchispa.us/api/commerce/`.

Snapshot probado el 15 de diciembre:

| Pieza | Referencia |
| --- | --- |
| API Commerce | `inneros-commerce-api-92dba7c4` |
| Avisos | `inneros-commerce-quote-mail-92dba7c4` |
| Volumen separado | `inneros_commerce_quote_data` |
| SQLite | `/data/commerce.db` |
| SMTP privado | `/opt/inneros-commerce/quote-notices.env`, 0600 |
| Backup | `/var/backups/inneros-commerce/mail-92dba7c4` |
| API anterior conservada detenida | `inneros-commerce-api-a535eabe` |
| Core Baires intocable | `inneros-cloud-core-1` |
| SHA Baires conservado | `931882e7b479904d5049bba6e38a6f98e27123d9` |

Baires conservó su arranque del 14 de noviembre y cero reinicios al comprobarlo.
No convertir ese dato histórico en una nueva certificación actual.
No reemplazar contenedores para "igualar" este snapshot.
Consultar plane/health, rutas, versiones y autor del despliegue antes de actuar.

`config.local.js.example` contiene `apiBases` cloud-first y fallback Tailscale.
No toda persona compradora tiene Tailscale: no confundir un fallback de acceso
privado con disponibilidad pública. El catálogo y ventas cloud no deben
depender de los servidores locales. `COMMERCE_DEPLOY.md` contiene instrucciones
históricas, no autorización para ejecutar ahora `docker compose up`.

## 7. Mapa de código y fuentes

| Pieza | Ruta |
| --- | --- |
| Backend | `platform/inneros_commerce/` |
| Servicio/pedidos/webhooks | `service.py`, `api.py`, `store.py` |
| Catálogo/precios/finanzas | `catalog.py`, `pricing.py`, `finance_engine.py` |
| Fulfillment y guardas | `entitlements.py`, `payment_guardian.py` |
| Credenciales | `credentials.py` |
| Stripe provider | `providers/stripe_checkout.py` |
| Formularios/avisos | `inquiries.py`, `inquiry_notices.py` |
| Apps | `production_app.py`, `staging_app.py` |
| Contifico | `contifico_bridge.py` |
| Storefront | `deploy/commerce-storefront/` |
| Panel | `deploy/commerce-admin/` |
| Sitio/escena | `deploy/innerchispa-site/` |
| API deploy | `deploy/commerce-api/` |
| Export | `platform/scripts/export_commerce_storefront.sh` |
| HTTPS staging Tailscale | `platform/scripts/tailscale_serve_commerce_staging.sh` |
| Tests | `platform/tests/test_commerce*.py`, `test_stripe_owner_vault_broker.py` |

Historial útil, NO tareas para repetir:

| Entrega | PR | Fuente |
| --- | --- | --- |
| Panel | 368 | `26614330976d17177acb033828569a98be02c456` |
| Coherencia | 371 | `310202a2e0d452e2084364750e66a123a82c0828` |
| Escena | 372 | `ba7040b47a182429c569ea0b5e58dfe7b4ac5c86` |
| Cotizaciones | 373 | `a535eabe1dcb342f88652866937a1e651a9bbe47` |
| Avisos correo | 393 | `92dba7c41ce976e64fe32adb5fb384fbdfef8ff2` |
| API Vultr fija | 394 | `1a0878a83868664ef118d3ab52109286dae8e57b` |

Evidencias anteriores disponibles en ESTA máquina, bajo
`C:\Users\hrlg\Documents\Codex\2026-09-18\est\`:

- `outputs/commerce-admin/ENTREGA.md`.
- `outputs/innerchispa-coherence/AUDITORIA-Y-ENTREGA.md`.
- `outputs/innerchispa-scene/ENTREGA.md`.
- `outputs/catalog-quotes/ENTREGA.md`.
- `outputs/commerce-mail/ENTREGA.md`.
- `outputs/commerce-mail/provider-delivery.json`,
  `final-mail-checks.json`, `cloud-final-receipt.json`,
  `stable-api-receipts.json`.

Los pendientes antiguos en esos informes se leen cronológicamente:
correo y clave sandbox YA se resolvieron. Su existencia no certifica live.
No ejecutar scripts QA antiguos que envían correos o eliminan datos.
Notion es respaldo narrativo opcional; este archivo es suficiente para arrancar.

## 8. Próximo trabajo, en orden y dentro del alcance

1. Repetir Paso 0 al comenzar el nuevo chat: confirmar HEAD, dirty tree,
   archivos de Commerce activos y responsable, bootstrap si MCP está disponible.
   Si no hay MCP, usar este archivo y herramientas locales sin inventar conexión;
   no bloquear la lectura/tests locales por falta de conector.
2. Consultar lo avanzado por Cursor/Nexus después de este corte. No crear
   OPS duplicadas ni reclamar tareas de DMX/coordinación.
3. Inspeccionar staging real, credenciales por referencia y endpoints test
   existentes. No volver a crear el broker ni la clave.
4. Completar signing secret/webhook con el responsable del entorno, sin
   DNS/deploy/privilegios nuevos no autorizados. Si falta aprobación para una
   mutación remota, dejar la acción exacta, no tocar producción a escondidas.
5. Probar flujo sandbox de punta a punta: cotización -> oferta técnica
   autorizada -> pedido -> Checkout/Payment Link -> webhook firmado ->
   paid -> entitlement y consulta buyer con su token.
6. Probar firmas inválidas, duplicados, reintentos tras fallo, eventos fuera
   de orden, moneda/importes y atribución de las tres marcas.
7. Revisar los riesgos de idempotencia/cliente global/Payment Links descritos
   arriba y corregir solo lo que siga pendiente, con tests acotados.
8. Preparar alcance/precio de ofertas para Rafael y soporte recurrente si
   es necesario. No extrapolar las condiciones de Baires.
9. Certificación live independiente, solo con autorización, precios aprobados,
   credenciales live, TLS, webhook, gates y rollback. Hoy NO_CERTIFIED.

### Pendientes comerciales separados

- `CONTIFICO_API_KEY` y facturación AG-17: reportado pendiente por Cursor;
  no verificado en todos los nodos por este cierre.
- Stock Contifico = 0 en las fuentes auditadas por Cursor: dato histórico,
  no inventario físico actual. No vender equipo con stock supuesto.
- No bloquear cotizaciones de software o sandbox por inventario físico.
- Datafast/Payphone son carriles distintos, no requisito de Stripe LLC.

## 9. Comandos Windows de arranque y evidencia

PowerShell; usar rutas con espacios entre comillas y expandir globs explícitos:

```powershell
Set-Location -LiteralPath 'C:\Users\hrlg\cursor anson\innerops-agentic-platform'
Get-Content -LiteralPath '.\AGENTS.md'
Get-Content -LiteralPath '.\docs\CODEX_INNEROS_BOOTSTRAP.md'
git status --short --branch
git log -1 --format="%H%n%ci%n%s"

$python = 'C:\Users\hrlg\Documents\Codex\2026-09-18\est\work\catalog-quotes\venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Verificar un Python/venv local con las dependencias de Commerce; no instalar ni copiar secretos a ciegas.'
}
$env:PYTHONPATH = "$PWD\platform;$PWD\platform\tests"
$run = Join-Path $PWD ("outputs\commerce-handoff-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $run | Out-Null
$tests = @((Get-ChildItem -LiteralPath platform/tests -Filter 'test_commerce*.py').FullName) +
    @((Join-Path $PWD 'platform/tests/test_stripe_owner_vault_broker.py'))
& $python -m pytest -q $tests --tb=short --basetemp (Join-Path $run 'pytest-temp') --junitxml (Join-Path $run 'pytest.xml')
```

No usar el glob literal de shell bash en Windows. No recolectar toda la
plataforma con un filtro `-k` tardío ni usar una DB comercial como fixture.
Basetemp debe ser un directorio nuevo: pytest elimina su contenido si ya existe.

Si se necesita iniciar la API para desarrollo, usar loopback `127.0.0.1`,
SQLite nueva de staging y puerto libre (8168 si disponible). Ver
`staging_app.py` antes de arrancar: no ejecutar `production_app` contra datos
reales ni habilitar env live. No se dejó un servidor local nuevo corriendo
como parte de este handoff documental.

### Formato del primer reporte del nuevo chat

Responder solo con:

1. Workspace, rama/HEAD y cambios ajenos preservados.
2. Paso 0: documentos leídos, bootstrap disponible o no, tests y evidencia.
3. Qué existe realmente y qué sigue pendiente de Stripe/webhook.
4. Siguiente acción concreta de Commerce y cualquier autorización que falte.

No responder con el backlog de ntfy/luces ni afirmar "todo listo" por CI.

## 10. Criterio de cierre

El usuario entiende el producto desde cualquiera de las tres webs, puede
cotizar con referencia persistida y el dueño recibe aviso verificable.
Una oferta aprobada completa Checkout sandbox con webhook firmado e
idempotente y entitlement correcto; el panel controla precio/publicación.
Diseño y Baires intactos. Live, recurrencia y facturación requieren evidencia
específica; no se dan por terminados por inferencia.

## 11. Actualización de ejecución Codex — 2026-12-16 (post-Paso 0)

- Checkout Windows reejecutado con los 12 archivos `test_commerce*.py` y
  `test_stripe_owner_vault_broker.py`: **118 passed, 1 warning, 7.19 s,
  exit code 0**. Evidencia:
  `outputs/commerce-handoff-20261216-093310/pytest.xml` (corrida previa de 113:
  `outputs/commerce-handoff-20261216-074808/pytest.xml`).
- Cambios locales limitados a Commerce: `platform/inneros_commerce/store.py`,
  `service.py`, `providers/stripe_checkout.py`, `api.py` y tests de Commerce.
  No se tocaron Codex, coordinación/DMX, Baires ni MCP. No hubo push ni merge.
  El despliegue acotado de sandbox posterior se documenta abajo.
- Idempotencia de webhooks: claim atómico con estados
  `processing`/`processed`/`retryable`/`pending_async`/`rejected`; un fallo
  transitorio se puede reentregar y completar sin duplicar fulfillment.
- Stripe: `RealStripeTransport` usa `StripeClient` por operación y credencial,
  sin mutar `stripe.api_key` global; las creaciones envían idempotencia estable
  a Stripe. Un fallo del proveedor deja el pago reintentable con la misma
  clave local y no crea entregas duplicadas de Payment Link.
- Webhooks: soporte para `checkout.session.async_payment_succeeded` y
  `checkout.session.async_payment_failed`, acknowledgment de sesiones
  `completed` aún `unpaid`, y HTTP 503 para fallos reintentables.
- Refunds/disputes: Checkout y Payment Link propagan `order_id`/`payment_id`
  en `payment_intent_data.metadata`; `charge.refunded` y
  `charge.dispute.created` resuelven el pedido vía metadata directa o
  PaymentIntent (lectura permitida por la clave restringida) y actualizan
  pedido/pago.
- Concurrencia de idempotencia: si dos creaciones compiten por la misma clave
  local, el `IntegrityError` recupera el pago existente y reintenta con el
  mismo `payment_id` y la misma idempotencia de Stripe.
- Payment Link con `price_data` anidado + `payment_intent_data.metadata` +
  `Idempotency-Key`: prueba real sandbox aceptada por Stripe test
  (`livemode=false`) y desactivada inmediatamente; consulta posterior confirmó
  **0 Payment Links activos**.
- Al corte local anterior seguía pendiente el E2E real con webhook firmado.
  El cierre real sandbox ejecutado después se documenta a continuación.

### Cierre E2E real sandbox — 2026-12-16

- Se autorizó por Stripe CLI una sesión separada de solo sandbox, se creó el
  endpoint de webhook test y se guardó el signing secret en Owner Vault AMD
  (`category=stripe`, `key=test_webhook_secret`, verificado con lectura de
  vuelta). La sesión CLI local se cerró con `stripe logout --all` y no quedó
  perfil CLI activo. La clave restringida `nexus_commerce_test_secret_key` no
  fue ampliada ni modificada.
- Endpoint Stripe test: `we_1UnHsPEcRognqHZBV5oiSPaC`, estado `enabled`,
  `livemode=false`, URL
  `https://accessone.innerchispa.us/api/commerce/stripe/webhook/test`, eventos
  `checkout.session.completed`, `checkout.session.async_payment_succeeded`,
  `checkout.session.async_payment_failed`, `charge.refunded`,
  `charge.dispute.created`.
- Se construyó en Vultr la imagen `inneros-commerce:codex-sandbox-20261216`
  desde la release `92dba7c4` más los cambios Commerce locales verificados.
  Contenedor activo: `inneros-commerce-api-codex-sandbox-20261216`
  (`source_sha=f46dd63c+commerce-sandbox-20261216`), mismo volumen
  `inneros_commerce_quote_data`, red `inneros-commerce-private` y alias
  `commerce-readonly`. Contenedor anterior detenido para rollback:
  `inneros-commerce-api-92dba7c4-prev`. Baires (`inneros-cloud-core-1`) no fue
  tocado: `StartedAt=2026-11-14T18:00:46Z`, `RestartCount=0`.
- Backup previo de SQLite:
  `/var/backups/inneros-commerce/codex-pre-sandbox-20261216.db` (0600,
  SHA-256 `0b592eca7234ef94aa753eae401d96ba9ece8aa64a60fb4ca660a972c51183b4`).
  En Vultr quedó `/opt/inneros-commerce/stripe-test.env` modo 0600 con las dos
  variables Stripe test; los valores no están en Git ni en logs.
- **Checkout real sandbox:** orden `ord_58fb01d966874f20`, pago
  `pay_4a3f5a271ea4400a`, sesión
  `cs_test_a05wgIW6yOPR8FKsgWq8lpFBqzu3kyCqLRjh3JwMpGWnH3SC56BjoaKyzG`.
  Stripe devolvió `payment_status=paid`, `livemode=false`, importe 59000 USD;
  webhook real procesado, pedido `fulfilled`, entitlement
  `ent_57fdb85002863d40` activo y consulta buyer con token HTTP 200.
  `payment_intent_data.metadata` confirmó `order_id`/`payment_id`.
- **Payment Link real sandbox:** orden `ord_fa7024ca84e34d19`, pago
  `pay_ddd36ad9893840f5`, link `plink_1UnHzZEcRognqHZB7A2R8FgX`. Pago real de
  prueba completado (`paid`, `livemode=false`), metadata propagada a Checkout
  Session y PaymentIntent, pedido `fulfilled`, entitlement
  `ent_c1ac49ef91090c95` activo y consulta buyer HTTP 200. El Payment Link fue
  desactivado; consulta posterior confirmó **0 Payment Links activos**.
- **Webhooks reales adicionales:** firma inválida → HTTP 400; replay del mismo
  evento → HTTP 200 duplicado; `checkout.session.async_payment_failed` tardío
  tras fulfillment → ignorado sin degradar; evento no manejado → HTTP 200
  ignorado. SQLite confirmó **1 fulfillment, 1 entitlement, 1 pago succeeded**
  para la orden de Checkout y los eventos `processed`.
- Oferta técnica temporal `SKU-CONNECT-BIZ-SETUP` usada solo en tenant
  `storefront`: visible en los tres canales mientras estuvo activa y luego
  revertida a borrador (revisión final 4, permisos efectivos todos `false`).
  `payments_enabled=false`; los tres catálogos públicos devuelven 0 ítems.
- Nota de provisioning: los entitlements reales quedaron activos con
  `module_ids=[]` porque el mapa actual `SKU_TO_MODULE` solo cubre SKUs demo y
  `storefront` no es un tenant provisionado en `product_modules`. Asignar un
  módulo/tenant al comprador real requiere decisión de producto; no se inventó
  un mapeo.
- Live, recurrencia y Contifico/AG-17 siguen fuera de este cierre y no
  certificados. `commerce.innerchispa.us` sigue sin resolver; el webhook y la
  API usan `accessone.innerchispa.us`, que es el `public_base` configurado.

### Suscripciones, ledger, DNS y provisioning — 2026-12-16 (segunda iteración)

- **DNS/ingress Commerce:** creado en Cloudflare el registro A
  `commerce.innerchispa.us` → `45.32.171.62` (DNS-only, TTL auto). En el
  ingress Caddy de Vultr se añadió el site block `commerce.innerchispa.us`
  (backup `/var/backups/inneros-commerce/Caddyfile.pre-commerce-subdomain-20261216`):
  `/api/commerce/*` y `/store/*` van a `commerce-readonly:8168`; la raíz
  redirige 302 a `https://www.innerchispa.us/commerce/`. Config validada y
  recargada; HTTPS respondió 200 al verificar con resolución directa. Algunos
  resolutores locales conservaban NXDOMAIN negativo y deben refrescar caché.
- **Provisioning:** pedidos de `storefront`/`buyer_self_service` de
  InnerChispa LLC se provisionan ahora bajo el tenant `innerchispa`, no bajo
  `storefront`. El entitlement guarda ese tenant. Los módulos siguen siendo
  solo los mapeados explícitamente en `SKU_TO_MODULE`; los SKUs reales sin
  candidato aprobado conservan `module_ids=[]` hasta definición de producto.
- **Suscripciones reales:** ofertas `monthly`/`annual` ya pueden habilitar
  Stripe test/live (live sigue apagado). Checkout y Payment Link crean modo
  `subscription` con `price_data.recurring`; se añadieron tablas
  `commercial_subscriptions` y `commerce_transactions`; webhooks
  `invoice.paid`, `invoice.payment_failed`, `customer.subscription.updated` y
  `customer.subscription.deleted` actualizados en el endpoint Stripe test.
  `invoice.payment_failed` marca la suscripción `past_due` sin revocar el
  entitlement automáticamente; cancelación marca suscripción `canceled` y
  entitlement `cancelled`.
- **Control de transacciones:** ledger SQLite cloud idempotente para pagos
  únicos, suscripciones, facturas pagadas/fallidas, refunds y disputas.
  Endpoints admin protegidos: `GET /api/commerce/admin/transactions` (con
  resumen por moneda/tipo) y `GET /api/commerce/admin/subscriptions`.
- **E2E real suscripción sandbox:** oferta temporal sobre el SKU real
  `SKU-CONNECT-BIZ-MONTHLY` a USD 79.00/mes; orden
  `ord_f316f41dcc544f37`, pago `pay_03a51db87e024610`, suscripción Stripe
  `sub_1UnJJeEcRognqHZBXFqb64Dp`. Stripe devolvió `livemode=false`; factura
  real test `in_1UnJJcEcRognqHZB0NZZJFks` pagada por USD 79.00. La suscripción
  local quedó `active`, `interval=month`, `current_period_end=2027-01-16`,
  entitlement bajo `innerchispa`; ledger registró `subscription_started` e
  `invoice_paid` 79.00. Un `invoice.payment_failed` firmado marcó `past_due`
  manteniendo entitlement activo; la cancelación real vía Stripe CLI produjo
  `customer.subscription.deleted`, dejando suscripción `canceled`, entitlement
  `cancelled` y ledger con `invoice_payment_failed` + `subscription_deleted`.
- **Limpieza:** oferta temporal revertida a borrador (revisión final 2),
  `payments_enabled=false`, catálogo público sin ofertas y suscripción test
  cancelada. No se activaron cobros reales.
- **Despliegue:** imagen `inneros-commerce:codex-sandbox-20261216-subscriptions`,
  contenedor activo `inneros-commerce-api-codex-sandbox-subscriptions`;
  anterior detenido para rollback
  `inneros-commerce-api-codex-sandbox-20261216-prev`; backup previo
  `/var/backups/inneros-commerce/codex-pre-subscriptions-20261216.db`
  SHA-256 `a08038e837164c8a2e97f3d5873b2f443b49a1bbc8301cf39347c72a51904a36`.
  Baires/core no fue tocado.
- **Precios encontrados en catálogo (no publicados):** Connect Essentials
  mensual 39.00 y Connect Business mensual 79.00 (piloto); Mini Cloud Shared
  149.00 y Dedicated 249.00 (piloto). Second Brain y otros mensuales figuran
  como propuesta. Access One no tiene tarifa general aprobada.
