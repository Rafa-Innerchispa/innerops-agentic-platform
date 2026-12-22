#!/bin/bash
# Run once as root on inneros-cloud-core after apply_ecosystem_edge_hardening.py vultr
set -euo pipefail
mkdir -p /etc/iptables
iptables-save >/etc/iptables/rules.v4
if ! dpkg -s iptables-persistent >/dev/null 2>&1; then
  DEBIAN_FRONTEND=noninteractive apt-get install -y iptables-persistent
fi
netfilter-persistent save || true
echo "Saved DOCKER-USER rules to /etc/iptables/rules.v4"