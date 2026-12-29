# Glosario en criollo — sin jerga de coordinación

## “Cluster ops 26-dic”

Son **cinco tareas** que ChatGPT/Cursor abrieron el **26 de diciembre** para arreglar coordinación, video IS01, GPU y avisos. El sistema automático las marcó **“completadas” demasiado pronto**; **no significa** que el video, el puente de avisos o Qwen AMD estén bien.

| ops_ | En una frase |
|------|----------------|
| ops_c8d7e44d0ef3 | Arreglar Temporal / Dev Swarm (P0) |
| ops_23e50ec3d774 | Desbloquear coordinación del documental IS01 |
| ops_bbbd7645b5f1 | GPU AMD no debe cortar renders |
| ops_58f652f431de | IS01: timeouts y producción local |
| ops_d80de5d135b4 | Avisos (correo/GitHub/local) |

**Tú no tienes que decidir nada ahora.** Cursor las sigue con **gates corregidos**; no se reabren en masa sin evidencia.

## “Prueba §14”

Es una **lista de comprobaciones** del documento estratégico: mientras AMD hace video, ¿siguen vivos MCP, ERP, tienda, relevo Intel, etc.?

Script automático (solo lectura): `platform/scripts/inneros_coexistence_acceptance_probe.py` (en Intel).

**No es un examen que tú hagas**; es un robot que mira puertos y estado del relevo.

## “dev_c41ab878ee13”

Id de una sesión del **Development Studio** (programar con OpenCode). Escaneo Intel **2026-12-27** (~59 s) en todas las colecciones de `pcdoctor_swarm` por `task_id` / `id` / `session_id` y en `ralfia_agent_messages`: **cero coincidencias**. Tratar como **cerrada/archivada**; no reabrir sin logs/OpenCode fuera de Mongo.

## “Pegar en Notion”

**Ya no hace falta que lo hagas tú.** Cursor creó la página [Prompts Rafael · InnerOS (dic 2026)](https://app.notion.com/p/443cb2deeb0f813ea782e85609ff84dc) bajo START HERE.