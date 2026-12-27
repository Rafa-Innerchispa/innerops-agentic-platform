#!/bin/bash
set -euo pipefail
mkdir -p /home/rlopez/projects/swap
NEW=/home/rlopez/projects/swap/inneros-swapfile-nvme
if [ ! -f "$NEW" ]; then
  fallocate -l 32G "$NEW"
  chmod 600 "$NEW"
  mkswap "$NEW" >/tmp/mkswap_nvme.log 2>&1
fi
if ! swapon --show=NAME --noheadings | grep -qx "$NEW"; then
  swapon -p 100 "$NEW"
fi
cp -a /etc/fstab /etc/fstab.bak.20261227-nvme-swap
python3 - <<'PY'
from pathlib import Path
p=Path('/etc/fstab'); t=p.read_text()
old='/home/rlopez/data/swap/inneros-swapfile none swap sw 0 0'
new='/home/rlopez/projects/swap/inneros-swapfile-nvme none swap sw,pri=100 0 0'
if new not in t:
    if old in t:
        t=t.replace(old, '# HDD swap (slow, legacy fallback only): '+old+'\n'+new)
    else:
        t=t.rstrip('\n')+'\n'+new+'\n'
    p.write_text(t)
print('fstab updated')
PY
echo '--- swapon'; swapon --show
echo '--- fstab swap lines'; grep -n swap /etc/fstab
echo '--- free'; free -h | head -3
