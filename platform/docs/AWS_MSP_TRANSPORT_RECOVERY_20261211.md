# AWS MSP transport — recuperación (11-dic-2026)

## Síntoma

`aws_msp.lab_transport_status.v1` → `CredentialRetrievalError` en perfil `inneros-msp-consumer` (host AMD).

## Causa verificada

- `inneros-msp-deployer-login`: STS **OK** (usuario deployer).
- `inneros-msp-deployer-sts` / `inneros-msp-consumer-sts`: **AccessDenied** en `sts:AssumeRole`.
- Histórico (20261205): sesión login válida pero **edad MFA &gt; 900 s** → denegación implícita al asumir rol.
- `credential_process` / `consumer_credential_process`: fallan con `temporary_session_unavailable_or_expired`.

Esto **no** es fallo de Evolution Bedrock ni del MCP compact.

## Acción exacta del propietario (MFA, una vez)

En AMD (`ralfiia-amd`), terminal interactiva:

```bash
/home/rlopez/.local/bin/aws login --remote --profile inneros-msp-deployer-login --region us-east-1
```

Completar MFA. Dentro de **15 minutos** verificar:

```bash
bash ~/innerops-agentic-platform/platform/scripts/inneros-aws-session-probe.sh
```

Debe mostrar `deployer_role`, `consumer_role` y ambos `credential_process` en `ok: true`.

## Automatización (sin sustituir MFA)

- Timer restaurado: `inneros-aws-login-keepalive.timer` (cada 12 min) ejecuta solo **probe** y registra en `~/.local/state/inneros-msp/aws-session-probe.log`.
- No renueva MFA; alerta cuando la cadena falla.

## Prueba integral tras MFA

Desde MCP (delega AMD):

1. `aws_msp.lab_transport_status.v1` — CloudWatch + EventBridge + SQS
2. `aws_msp.lab_sqs_preflight.v1`
3. `aws_msp.lab_consume_once.v1` con `approval_id` del propietario (un solo consumo)

Qwen AMD: `http://127.0.0.1:8000/v1/chat/completions` (perfil lab plane).

## Estado al cierre de este documento

| Check | Estado |
| --- | --- |
| deployer_login STS | PASS |
| deployer/consumer AssumeRole | **BLOCKED_MFA** hasta login remoto |
| CloudWatch/EventBridge via deployer role | **BLOCKED** (misma cadena) |
| SQS lectura vía operador `innerchispa-msp` | PASS (solo GetQueueAttributes; no sustituye consumer) |
| Qwen local AMD | PASS (modelo listado en vLLM) |

## Evidencia

Probe JSON lines en `~/.local/state/inneros-msp/aws-session-probe.log` (AMD).