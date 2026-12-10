#!/usr/bin/env bash
# Minimal UFW firewall baseline for Vultr Commerce host (never expose 8168 publicly).
set -euo pipefail

ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp comment 'SSH (restrict source IP in Vultr Cloud Firewall)'
ufw allow 80/tcp comment 'HTTP ACME / redirect'
ufw allow 443/tcp comment 'HTTPS Commerce API'
ufw status verbose
