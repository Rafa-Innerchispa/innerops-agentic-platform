import base64
import os
import subprocess

KEY = os.path.join(os.environ["USERPROFILE"], ".ssh", "id_ed25519_cursor")
REMOTE_SCRIPT = r'''
set -uo pipefail
cd /home/rlopez/inneros/inneros_core/platform
echo "=== A2A STATUS ==="
curl -s --max-time 6 http://127.0.0.1:8101/a2a/status
echo
echo "=== AG-55 CARD ==="
curl -s --max-time 6 http://127.0.0.1:8101/a2a/AG-55/.well-known/agent-card.json
echo
echo "=== AG-42 CARD ==="
curl -s --max-time 6 http://127.0.0.1:8101/a2a/AG-42/.well-known/agent-card.json
echo
echo "=== AG-59 CARD ==="
curl -s --max-time 6 http://127.0.0.1:8101/a2a/AG-59/.well-known/agent-card.json
echo
echo "=== ENV A2A/PUBLIC ==="
grep -E "^(A2A_|RAPHI_IA_PUBLIC_URL|BROWSER_BROKER|BROWSER_OPS)" .env 2>/dev/null || echo none
echo "=== SERVICE EXEC ==="
systemctl --user cat ralfia-app.service | grep -E "ExecStart|Environment|WorkingDirectory"
'''
b64 = base64.b64encode(REMOTE_SCRIPT.encode()).decode()
cmd = [
    "ssh", "-i", KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
    "rlopez@192.168.1.4",
    f"echo {b64} | base64 -d > /tmp/_probe_a2a.sh && bash /tmp/_probe_a2a.sh",
]
r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
print(r.stdout)
print("ERR:", r.stderr[-800:])
