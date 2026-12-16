# InnerOS FlashOps

Hackathon **Fireworks Ultra-fast Buildathon 2026** — track Startup, team InnerChispa.

Real-time multi-agent incident intelligence: raw infrastructure signals become an
evidence-backed operational decision, verified against the host before and after
any mutation. Cloud inference (Fireworks Nexus) and local inference (AMD Radeon
Pro, Qwen3-Coder-30B via vLLM) run the *same* prompt and are measured side by side.

## What is actually real here

Nothing in this demo is synthetic at the inference or telemetry layer.

- **Telemetry** is read from the live host: load average, CPU utilisation, memory,
  real `df` on every mount, and auth-failure counts from the journal.
- **Fault injection** starts real CPU burners and a real disk filler, then measures
  the host's response. It is bounded (120 s, 896 MB) and removable.
- **Correlation** is a real completion call to whichever lane is selected, with
  latency and tokens/second measured per lane.
- **Remediation** kills the burners, frees the disk, re-reads the host, and records
  whether the critical-alert count actually dropped.

## Measured result (AMD, 2026-12-15)

Correlation of a live CPU incident, local lane:

| metric | value |
|---|---|
| model | `QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ` |
| latency | 2.44 s |
| throughput | 64.3 tok/s |
| confidence | 0.75 |
| evidence items | 4 |

The model returned strict JSON, correctly identified high CPU as the root cause,
and proposed investigation rather than an unverified mutation.

Remediation, human-approved first:

| metric | before | after |
|---|---|---|
| CPU | 87.9 % | **0.4 %** |
| load1 | 4.32 | 4.05 |
| free disk | 199.8 GB | 200.8 GB |
| verified | — | **true** |

Receipts for both steps are pinned in `receipts/` and are the submission evidence.

## The point being demonstrated

Two things that on-call automation usually gets wrong, and that this pipeline
refuses to do:

1. **Inference is measured, not assumed.** Every run records its lane, model,
   latency and throughput, so the choice between cloud and local is a number
   rather than an opinion. Local inference at 64 tok/s on owned hardware is
   sufficient for correlation, which is the argument for keeping routine work
   off paid credits.
2. **Mutation requires a verified before/after.** An action is not "done" because
   a command exited zero. `verified` is computed from the host: critical alerts
   must fall to zero and free disk must not regress.

## Run it

On the host that has the vLLM endpoint (AMD):

```bash
FLASHOPS_PORT=8792 python -m service.server
```

Then, in order:

```bash
curl -X POST localhost:8792/api/inject                        # real fault
curl -X POST localhost:8792/api/correlate -d '{"lane":"local"}'   # measured inference
curl -X POST localhost:8792/api/approve -d '{"by":"operator"}'    # human gate
curl -X POST localhost:8792/api/remediate -d '{"by":"operator"}'  # verified fix
```

Open `http://<host>:8792/` for the UI.

### Lanes

| lane | endpoint | requires |
|---|---|---|
| `local_qwen` | `http://127.0.0.1:8000/v1/chat/completions` | vLLM serving the Qwen model |
| `nexus_auto` | `https://api.fireworks.ai/inference/v1/chat/completions` | `FIREWORKS_API_KEY` |

`{"lane":"both"}` runs both and returns both measurements. If a lane is
unavailable it reports the reason instead of failing the demo.

## Safety

- Fault injection is time-bounded and disk-bounded, and always removable.
- `remediate` is the only endpoint that mutates, and it only stops what `inject`
  started.
- Every mutation writes a receipt with the before/after host state.
- Nothing here touches customer data, DNS, or production deployments.

## Docs

- MVP scope: `docs/MVP.md`
- **Nexus + Cursor (reconectar en Windows):** `docs/NEXUS_CURSOR_RECONNECT.md` — scripts en `scripts/nexus-login-owner.bat` y `scripts/nexus-cursor-connect.bat`
- Notion dossier: [Fireworks Ultra-fast Buildathon 2026 — InnerOS FlashOps](https://app.notion.com/p/437cb2deeb0f81169210fd1bb5930135)
