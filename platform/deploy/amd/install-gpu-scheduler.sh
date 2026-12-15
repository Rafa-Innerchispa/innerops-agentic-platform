#!/usr/bin/env bash
# Instalar/actualizar el scheduler de GPU en el nodo AMD.
#
# Se ejecuta desde el propio nodo porque systemd --user no se maneja bien por
# SSH con quoting anidado, y un error de quoting aquí deja la GPU en un estado
# que nadie pidió.
set -euo pipefail

PLATFORM="/home/rlopez/inneros/inneros_core/platform"
UNIT_DIR="$HOME/.config/systemd/user"
STATE_DIR="/home/rlopez/data/ralfia"

echo "[1/5] estado y directorios"
mkdir -p "$STATE_DIR" "$PLATFORM/../var/video_studio"

echo "[2/5] permisos del switcher"
chmod +x "$PLATFORM/deploy/amd/gpu_switch.py"

echo "[3/5] unidad systemd"
mkdir -p "$UNIT_DIR"
cp "$PLATFORM/systemd/inneros-gpu-scheduler.service" "$UNIT_DIR/"
systemctl --user daemon-reload

echo "[4/5] horario por defecto (chat 07-23, video 23-07)"
if [[ ! -f "$STATE_DIR/gpu-schedule.json" ]]; then
  cat > "$STATE_DIR/gpu-schedule.json" <<'JSON'
{
  "enabled": true,
  "windows": [
    {"mode": "chat",  "start": "07:00", "end": "23:00"},
    {"mode": "video", "start": "23:00", "end": "07:00"}
  ]
}
JSON
  echo "  creado $STATE_DIR/gpu-schedule.json"
else
  echo "  ya existe, no lo toco"
fi

echo "[5/5] arrancar y habilitar"
systemctl --user enable --now inneros-gpu-scheduler.service
sleep 2
systemctl --user --no-pager status inneros-gpu-scheduler.service | head -12

echo
echo "estado actual:"
"$PLATFORM/venv/bin/python3" "$PLATFORM/deploy/amd/gpu_switch.py" status || true
