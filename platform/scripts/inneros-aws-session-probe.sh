#!/usr/bin/env bash
# Read-only STS chain probe (deployer login + deployer/consumer roles). No AWS writes.
set -euo pipefail
AWS="${AWS:-/home/rlopez/.local/bin/aws}"
export AWS_PAGER=""
export AWS_EC2_METADATA_DISABLED=true
json() { "$AWS" --region us-east-1 --output json "$@"; }
out="$(mktemp)"
trap 'rm -f "$out"' EXIT
status=0
probe() {
  local name="$1" profile="$2"
  if json sts get-caller-identity --profile "$profile" >"$out" 2>/dev/null; then
    python3 -c "import json,sys; d=json.load(open('$out')); print(json.dumps({'check':'$name','ok':True,'arn':d.get('Arn')}))" 
  else
    status=1
    echo "{\"check\":\"$name\",\"ok\":false}"
  fi
}
probe deployer_login inneros-msp-deployer-login
probe deployer_role inneros-msp-deployer-sts
probe consumer_role inneros-msp-consumer-sts
if /usr/bin/python3 /home/rlopez/.config/inneros-msp/credential_process.py >/dev/null 2>&1; then
  echo '{"check":"deployer_credential_process","ok":true}'
else
  status=1
  echo '{"check":"deployer_credential_process","ok":false}'
fi
if /usr/bin/python3 /home/rlopez/.config/inneros-msp/consumer_credential_process.py >/dev/null 2>&1; then
  echo '{"check":"consumer_credential_process","ok":true}'
else
  status=1
  echo '{"check":"consumer_credential_process","ok":false}'
fi
exit "$status"