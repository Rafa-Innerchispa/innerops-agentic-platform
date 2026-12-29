# InnerOS — prompts rápidos para Rafael (owner)

**Versión:** 2026-12-27  
**Uso:** Copiar una tarjeta al pedir trabajo en Cursor, Codex, Antigravity o ChatGPT (MCP). No sustituye `ops_…` ni bootstrap; evita pegar chats largos.

## 0. Sin memorizar ops_ — cómo mandar tareas (Rafael)

→ **[INNEROS_MANDAR_TAREAS_OWNER.md](INNEROS_MANDAR_TAREAS_OWNER.md)** — lenguaje natural, nombre corto (índice humano), qué pegar en chat nuevo.

## 0b. Detalle técnico (agentes)

→ **[INNEROS_CHAT_ARRANQUE_UNIVERSAL.md](INNEROS_CHAT_ARRANQUE_UNIVERSAL.md)** — bootstrap MCP + Universal Memory.

## Carril (elegir uno)

| ID | Cuándo |
|----|--------|
| **A** | Coordinación, MCP, Temporal, Dev Swarm, certificación |
| **B** | CreatorCore, IS01, video, GPU, YouTube |
| **C** | Commerce, Stripe, tenants, Access One |
| **D** | ERPNext, Contífico, Proxmox, administración |

Detalle: [INNEROS_CARRILES.md](INNEROS_CARRILES.md)

---

### 1. Retomar una operación existente

```text
InnerOS — carril <A|B|C|D>
Retoma ops_<id> con el agente actual. Bootstrap MCP (inneros_resume_ops_task / agent_context_bootstrap).
Lee ESTADO VIVO del handoff Notion y Mongo list_ops_tasks para esa ops. No crees ops nueva. No recover en paralelo sin preflight.
Entrega: checkpoint + SHA + tests + siguiente acción única.
```

### 2. Crear o ampliar una orden (una autorización)

```text
InnerOS — carril <A|B|C|D>
<objectivo en una frase>
Autorizo una vez al inicio; reintentos internos OK dentro del mismo ops_ y alcance. No gasto externo sin permiso. No deploy/merge sin permiso explícito.
Si no hay ops_: crear create_ops_task con carril en título o payload.execution_lane.
```

### 3. Solo consultar (read-only)

```text
InnerOS — read-only, carril <A|B|C|D>
Consulta estado vivo (Mongo, Temporal, runtime). No modificar código, DNS, Stripe, GPU, ni recover. Reportar discrepancias execution vs certification vs deploy.
```

### 4. Cambiar de agente (misma orden)

```text
InnerOS — misma ops_<id>, carril <A|B|C|D>
Continúa Codex|Cursor|Antigravity|Meta (Muse) con agent_id correcto. Checkpoint previo obligatorio. Mismo worktree si existe.
```

Desde cualquier chat conectado (no hace falta abrir otro IDE): **mándale a Codex / Cursor / Antigravity / Meta / Muse** + el encargo. InnerOS crea o reasigna la misma `ops_*`. Muse es la suscripción de Meta que ya pagas, misma figura que Cursor/Codex/Antigravity.

### 5. Pedir cierre honesto

```text
InnerOS — ops_<id>
Cierre solo con evidencia: comandos pytest/smoke, exit_code, paths, commit SHA, runtime SHA si aplica.
Mongo completed ≠ producto terminado. Etiqueta ADMIN_CLOSED_PROVISIONAL solo si es desatasco administrativo, no PASS Dot.
```

---

## Enlaces

- Arranque por fases: [INNEROS_ARRANQUE_FASES_20261227.md](INNEROS_ARRANQUE_FASES_20261227.md)
- Estrategia owner (dic 2026): [INNEROS_ESTRATEGIA_CONTINUIDAD_20261227.md](INNEROS_ESTRATEGIA_CONTINUIDAD_20261227.md)
- VMs Proxmox: `C:\Users\hrlg\Documents\Codex\2026-12-16\soy-rafael-l-pez-contin-a\docs\INNEROS_VM_ACCESS_FOR_CURSOR.md`
- Owner PWA (Tailscale): `http://100.94.99.12:8244/owner-ops/`