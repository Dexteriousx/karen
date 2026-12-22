#!/bin/bash
# Держит лицо Карен на экране: если окно закрылось (✕, Esc, сбой) — открывает снова.
# Не открывает, если Карен ушла спать («выключись»: в состояние.json "выход": true).
# Файл состояния — рядом с Karen2.py (папка репозитория), его пишет голосовая Карен.
URL="$1"; DIR="$(dirname "$(readlink -f "$0")")"
STATE="${KAREN_STATE_FILE:-$DIR/состояние.json}"
while true; do
  rm -f "$HOME/.config/karen-kiosk/"Singleton*
  chromium --user-data-dir="$HOME/.config/karen-kiosk" --kiosk --noerrdialogs --disable-infobars \
    --ozone-platform=wayland --autoplay-policy=no-user-gesture-required --disk-cache-size=1 "$URL"
  grep -q '"выход": true' "$STATE" 2>/dev/null && break
  echo "$(date +%T) лицо закрылось - открываю снова"; sleep 2
done
