#!/bin/bash
# Запуск всей Карен: клонированный голос (XTTS) + лицо + голос/слух. Язык: русский.
# Всё работает как фоновые службы systemd --user, повторный запуск не плодит копии.
# Остановить: ~/karen-stop.sh  (или сказать «выключись»)
# Прежняя версия скрипта (казахский, голос edge-tts): ~/karen-start.before-clone-ru.sh
DIR="$HOME/Жүктемелер"
LOG="$HOME/.cache/karen-logs"; mkdir -p "$LOG"
URL='http://127.0.0.1:8765/%D0%9B%D0%B8%D1%86%D0%BE%20%D0%9A%D0%B0%D1%80%D0%B5%D0%BD.backup3.html?v=wave'
KAREN_LANG="${KAREN_LANG:-ru}"
# Голос Карен (XTTS) считает видеокарта NVIDIA. На Raspberry Pi её нет: там фраза считалась бы минутами,
# поэтому на Pi сервер голоса не запускаем, а берём его с ноутбука — адрес KAREN_CLONE_URL
# (например http://<адрес ноутбука в tailscale>:5005) в ~/.config/karen-robot.env.
[ -f "$HOME/.config/karen-robot.env" ] && { set -a; . "$HOME/.config/karen-robot.env"; set +a; }
if command -v nvidia-smi >/dev/null; then
  CLONE_URL="${KAREN_CLONE_URL:-http://127.0.0.1:5005}"; LOCAL_VOICE=1
else
  CLONE_URL="${KAREN_CLONE_URL:-}"; LOCAL_VOICE=
  [ -n "$CLONE_URL" ] || echo "Нет видеокарты и не задан KAREN_CLONE_URL (адрес сервера голоса на ноутбуке) в ~/.config/karen-robot.env"
fi
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
GUI="--setenv=WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-wayland-0} --setenv=DISPLAY=${DISPLAY:-:0} --setenv=XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR"

running() { systemctl --user is-active --quiet "$1"; }
start() { systemctl --user reset-failed "$1" 2>/dev/null; systemd-run --user -q --unit="$@"; }

# 1. Клонированный голос Карен (XTTS-v2, ru/en) — только там, где есть видеокарта
if [ -n "$LOCAL_VOICE" ] && ! running karen-voice-clone; then
  start karen-voice-clone --working-directory="$HOME/karen-github" --setenv=COQUI_TOS_AGREED=1 \
    --setenv=PYTHONUNBUFFERED=1 -p StandardOutput=file:"$LOG/voice-clone.log" -p StandardError=file:"$LOG/voice-clone.log" \
    ./karen-voice-start.sh
fi
if [ -n "$CLONE_URL" ]; then
  echo -n "Жду голос Карен ($CLONE_URL)"
  for i in $(seq 1 $([ -n "$LOCAL_VOICE" ] && echo 60 || echo 5)); do
    curl -s -m 3 "$CLONE_URL/health" >/dev/null && { echo " - готов"; break; }
    echo -n "."; sleep 3
  done
  curl -s -m 3 "$CLONE_URL/health" >/dev/null || echo " - не ответил: Карен молчит, пока он не заработает (ноутбук включён, на зарядке, ./karen-voice-start.sh?)"
fi

# 2. Лицо: веб-сервер + окно Chromium (само открывается снова, если закрылось)
running karen-face-http || start karen-face-http --working-directory="$DIR" python3 -m http.server 8765 --bind 127.0.0.1
sleep 1
running karen-face || start karen-face $GUI "$HOME/karen-face-loop.sh" "$URL"

# 3. Голос и слух Карен (перезапуск, если сторож микрофона её остановил)
if ! running karen; then
  start karen $GUI --setenv=KAREN_LANG="$KAREN_LANG" --setenv=KAREN_CLONE_URL="$CLONE_URL" --setenv=KAREN_CLONE_TOKEN="${KAREN_CLONE_TOKEN:-}" \
    bash -c "while true; do '$HOME/karen-env/bin/python' -u '$DIR/Karen2.py'; [ \$? -eq 0 ] && break; echo '--- перезапуск через 3 с ---'; sleep 3; done >'$LOG/karen.log' 2>&1"
fi
echo "Карен запущена (язык: $KAREN_LANG): лицо + клонированный голос ${CLONE_URL:-(не задан)}. Лог: $LOG/karen.log"
