# InnerOS FlashOps — MVP (hackathon)

## Demo narrative (90 s)

1. Inject synthetic alert burst (CPU + disk + auth failures).
2. **Correlator agent** (local Qwen) groups events into one incident hypothesis.
3. **Policy agent** proposes action with evidence links (logs, metrics snippets).
4. **Human gate** — approve / reject in UI.
5. Optional: one turn routed via **Nexus Auto** for comparison latency banner.

## Deliverables

- Runnable demo script + README
- Screen recording (desktop + mobile if UI)
- Notion submission block + GitHub repo link
- Evidence: Nexus Analytics screenshot + local receipt JSON

## Out of scope for MVP

- Production on-call paging
- Real customer data
- DNS / public deploy