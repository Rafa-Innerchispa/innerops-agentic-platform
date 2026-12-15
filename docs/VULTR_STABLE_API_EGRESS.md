# Stable API egress for a dynamic local public IP

The ISP public IP is not a suitable Vultr API allowlist entry. The verified
diagnosis was HTTP 401 `Unauthorized IP address` from AMD, while the same
credential received HTTP 200 from the existing Vultr VM's static public IP.

The provider adapter can now send Vultr API requests over a host-key-verified
SSH connection to that VM. Only Vultr API traffic uses this
route. No LAN default route, exit node, web proxy listener, firewall allow-all
rule or new VM is required. Existing owner approvals and cloud action gates
remain in the adapter before execution.

Private configuration, read on each provider request:

```
~/.config/inneros/vultr-api-transport.json
```

Use mode 0600 and keys `transport` (`ssh`), `host` (the static VM IP), `user`
and `identity_file` (the dedicated absolute SSH key path). The production SSH
account is unprivileged, password-locked and restricted to a root-owned forced
command running the bridge. The key cannot open a shell or forward ports.
AMD and Intel each use that scoped identity; no root SSH key is copied to Intel.
The API token is
read from Owner Vault and sent through SSH stdin; it is not saved on the VM
or included in process arguments. The remote code accepts only the current
Vultr account/list/instance operations and always targets api.vultr.com over
verified HTTPS. Timeout or transport failures never trigger a blind direct
retry, especially for provisioning or deletion.

The stable VM IP was already accepted by the account's API allowlist, so
no allowlist or firewall change is necessary. Preserve that entry if the
local ISP address changes. If this VM is replaced, authorize the replacement
static management IP deliberately. Keep the web console as the recovery path
if the management VM is unavailable; this route does not claim to remove
Cloudflare challenges or account MFA on the Vultr web console.

Rollout: preserve deployed file hashes and private config, back up, patch
only this adapter and transport, verify account/list read-only calls and dry-run
write gates, then verify the live MCP caller. Do not deploy an old main or restart
Baires. If a live MCP process has cached the previous module, perform only the
documented scoped runtime reload/restart after checking active operations.
