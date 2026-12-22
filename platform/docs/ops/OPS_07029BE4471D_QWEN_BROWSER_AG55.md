# OPS ops_07029be4471d — Qwen dirige AG-55 de forma autónoma en sandbox

## Resultado

Qwen local, ejecutándose dentro de OpenCode (`inneros-qwen/qwen3-coder-30b`), recibió la instrucción de rellenar un formulario sandbox mediante AG-55 y extraer el resultado. Qwen decidió invocar la herramienta nativa `shell`, ejecutó el puente CLI hacia AG-55, cometió un error de sintaxis en la primera llamada (`--loopback_loopback-port`), leyó el error, **corrigió el comando y reintentó**.

Segundo intento, verificado:

- `fill_form` AG-55 → `ok=true`, campos rellenados `#name`, `#email`.
- `extract` AG-55 → `text="FORM_OK | Rafael Qwen | qwen@inneros.test"`.
- Respuesta final del asistente: exactamente `FORM_OK | Rafael Qwen | qwen@inneros.test`.
- `outcome=succeeded`; dos llamadas `shell` registradas, una fallida y una exitosa.

Captura: `outputs/evidence/p3_qwen_ag55_sandbox_form.png`.
Evidencia versionada: `platform/var/evidence/ops_07029be4471d_qwen_browser_ag55_validation.json`.

## Componente añadido

`platform/scripts/inneros_browser_ops_cli.py`: puente CLI fino sobre `ag55_browser_ops_agent.agent_browser_run_task`; obliga `dry_run=False` explícito, conserva el guard de URL/perfil aislado de AG-55 y emite JSON. No crea otro navegador ni otra política de allowlist.

## Límites

El sandbox loopback y el helper fueron preparados por Codex; Qwen dirigió y corrigió la ejecución de las tareas AG-55. Esto completa un avance fuerte de P3, pero **no certifica todavía**: navegación abierta a sitios externos, envío real de formularios con confirmación, navegador visible mediante noVNC/WebRTC ni relevo humano para MFA/CAPTCHA. No se automatizó evasión de controles. Servidor y perfil temporales fueron eliminados.
