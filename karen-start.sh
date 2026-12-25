#!/bin/bash
# Запуск всей Карен: клонированный голос (XTTS) + лицо + голос/слух. Язык: русский.
# Всё работает как фоновые службы systemd --user, повторный запуск не плодит копии.
# Остановить: ~/karen-stop.sh  (или сказать «выключись»)
# Прежняя версия скрипта (казахский, голос edge-tts): ~/karen-start.before-clone-ru.sh
# Всё берётся из папки репозитория ~/karen-github: обновить Карен = git pull. Старая копия ~/Жүктемелер — запасная.
DIR="${KAREN_DIR:-$HOME/karen-github}"
[ -f "$DIR/Karen2.py" ] || DIR="$HOME/Жүктемелер"
LOG="$HOME/.cache/karen-logs"; mkdir -p "$LOG"
URL='http://127.0.0.1:8765/%D0%9B%D0%B8%D1%86%D0%BE%20%D0%9A%D0%B0%D1%80%D0%B5%D0%BD.backup3.html?v=wave'
KAREN_LANG="${KAREN_LANG:-ru}"
# Голос: KAREN_CLONE_URL — из окружения или ~/.config/karen-robot.env. На Pi нет видеокарты (фраза 25-47 с), поэтому
# лучше голос с ноутбука: там запускают karen-voice-for-robot.ps1, он пробрасывает сервер голоса на Pi как
# 127.0.0.1:5006 (KAREN_CLONE_URL=http://127.0.0.1:5006). Тогда свой медленный сервер на Pi не запускаем.
[ -n "$KAREN_CLONE_URL" ] || KAREN_CLONE_URL="$(grep -m1 '^KAREN_CLONE_URL=' "$HOME/.config/karen-robot.env" 2>/dev/null | cut -d= -f2- | tr -d '"')"
CLONE_URL="${KAREN_CLONE_URL:-http://127.0.0.1:5005}"
# секрет сервера голоса (если он задан на ноутбуке) — оттуда же
[ -n "$KAREN_CLONE_TOKEN" ] || KAREN_CLONE_TOKEN="$(grep -m1 '^KAREN_CLONE_TOKEN=' "$HOME/.config/karen-robot.env" 2>/dev/null | cut -d= -f2- | tr -d '"')"
# Ключ Gemini — из окружения или из настроек пульта ~/.config/karen-web.env
[ -n "$GEMINI_API_KEY" ] || GEMINI_API_KEY="$(grep -m1 '^GEMINI_API_KEY=' "$HOME/.config/karen-web.env" 2>/dev/null | cut -d= -f2- | tr -d '"')"
# Микрофон: KAREN_MIC (часть имени, например "USB PnP"), KAREN_MIC_GAIN, KAREN_MIC_THRESHOLD — если заданы
MIC=(); for v in KAREN_MIC KAREN_MIC_GAIN KAREN_MIC_THRESHOLD; do [ -n "${!v}" ] && MIC+=(--setenv="$v=${!v}"); done
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
GUI="--setenv=WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-wayland-0} --setenv=DISPLAY=${DISPLAY:-:0} --setenv=XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR"

running() { systemctl --user is-active --quiet "$1"; }
start() { systemctl --user reset-failed "$1" 2>/dev/null; systemd-run --user -q --unit="$@"; }

# 1. Клонированный голос Карен (XTTS-v2, ru/en); упал — systemd поднимает снова. На Pi грузится ~1,5 мин, ждём до 5 мин
CLONE_URL1="${CLONE_URL%%,*}"   # для проверки — первый из списка
if [ "$CLONE_URL" != "http://127.0.0.1:5005" ]; then
  systemctl --user stop karen-voice-clone 2>/dev/null   # голос с ноутбука — свой сервер не нужен (и не грузит процессор)
  echo "Голос Карен: $CLONE_URL"
elif ! running karen-voice-clone; then
  start karen-voice-clone -p Restart=on-failure -p RestartSec=5 --working-directory="$HOME/karen-github" --setenv=COQUI_TOS_AGREED=1 \
    --setenv=PYTHONUNBUFFERED=1 -p StandardOutput=file:"$LOG/voice-clone.log" -p StandardError=file:"$LOG/voice-clone.log" \
    ./karen-voice-start.sh
fi
echo -n "Жду голос Карен"
WAIT=100; [ "$CLONE_URL" = "http://127.0.0.1:5005" ] || WAIT=3   # ноутбук либо уже готов, либо выключен
for i in $(seq 1 $WAIT); do
  curl -s -m 3 "$CLONE_URL1/health" >/dev/null && { echo " - готов"; break; }
  echo -n "."; sleep 3
done
curl -s -m 3 "$CLONE_URL1/health" >/dev/null || echo " - не ответил: Карен молчит, пока голос не заработает (запасного голоса нет)"

# 2. Лицо: веб-сервер + окно Chromium (само открывается снова, если закрылось)
running karen-face-http || start karen-face-http --working-directory="$DIR" python3 -m http.server 8765 --bind 127.0.0.1
sleep 1
running karen-face || start karen-face $GUI "$DIR/karen-face-loop.sh" "$URL"

# 3. Голос и слух Карен (перезапуск, если сторож микрофона её остановил)
if ! running karen; then
  start karen $GUI "${MIC[@]}" --setenv=GEMINI_API_KEY="$GEMINI_API_KEY" --setenv=KAREN_LANG="$KAREN_LANG" --setenv=KAREN_CLONE_URL="$CLONE_URL" --setenv=KAREN_CLONE_TOKEN="$KAREN_CLONE_TOKEN" --setenv=KAREN_CLONE_MAX_WAIT="${KAREN_CLONE_MAX_WAIT:-30}" --setenv=KAREN_CLONE_SLOW="${KAREN_CLONE_SLOW:-25}" --setenv=KAREN_CLONE_TIMEOUT="${KAREN_CLONE_TIMEOUT:-60}" \
    bash -c "while true; do '$HOME/karen-env/bin/python' -u '$DIR/Karen2.py'; [ \$? -eq 0 ] && break; echo '--- перезапуск через 3 с ---'; sleep 3; done >'$LOG/karen.log' 2>&1"
fi
echo "Карен запущена из $DIR (язык: $KAREN_LANG): лицо + клонированный голос. Лог: $LOG/karen.log"
