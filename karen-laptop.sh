#!/bin/bash
# Проверка Карен на ноутбуке: клонированный голос (XTTS на видеокарте) + лицо в браузере + слух через
# встроенный микрофон. Говорите — в терминале видно, через сколько секунд после конца фразы Карен начала отвечать.
# Остановить: Ctrl+C (сервер голоса и лицо остановятся тоже).
# Ноутбук держите на зарядке: от батареи голос считается в несколько раз медленнее.
cd "$(dirname "$0")"
set -a; . "$HOME/.config/karen-web.env"; set +a     # GEMINI_API_KEY
[ -f "$HOME/.config/karen-voice.env" ] && { set -a; . "$HOME/.config/karen-voice.env"; set +a; }   # KAREN_CLONE_TOKEN
LOG="$HOME/.cache/karen-logs"; mkdir -p "$LOG"
PY="${KAREN_PY:-$HOME/karen-env/bin/python}"
CLONE="http://127.0.0.1:5005"

[ "$(cat /sys/class/power_supply/*/online 2>/dev/null | head -1)" = 0 ] && echo "Внимание: ноутбук на батарее — голос будет медленным"

pids=(); started_voice=
trap 'kill "${pids[@]}" 2>/dev/null; [ -n "$started_voice" ] && pkill -f "web/voice_clone_server.py"' EXIT

if ! curl -s -m 2 "$CLONE/health" >/dev/null; then
  ./karen-voice-start.sh >"$LOG/voice.log" 2>&1 & pids+=($!); started_voice=1
  echo -n "Жду голос Карен (модель грузится ~30 с)"
  for i in $(seq 1 60); do
    curl -s -m 2 "$CLONE/health" >/dev/null && break
    echo -n "."; sleep 2
  done
  echo
fi
curl -s -m 2 "$CLONE/health" && echo || echo "Голос не поднялся (лог: $LOG/voice.log) — Карен будет молчать, пока он не поднимется"

# Лицо: страница читает состояние.json, которое пишет Karen2.py рядом с собой
python3 -m http.server 8766 --bind 127.0.0.1 >/dev/null 2>&1 & pids+=($!)
sleep 1
xdg-open 'http://127.0.0.1:8766/%D0%9B%D0%B8%D1%86%D0%BE%20%D0%9A%D0%B0%D1%80%D0%B5%D0%BD.backup3.html?v=wave' >/dev/null 2>&1

# Микрофон: выбранный в системе (например, наушники EarPods). Если системный — виртуальный Loopback,
# берём USB-микрофон, а если его нет — встроенный. Свой: PULSE_SOURCE=<имя из pactl list sources short>
if [ -z "$PULSE_SOURCE" ]; then
  PULSE_SOURCE=$(pactl get-default-source)
  case "$PULSE_SOURCE" in *snd_aloop*|*.monitor|"")
    PULSE_SOURCE=$(pactl list sources short | awk '$2 ~ /^alsa_input\.usb/ {print $2; exit}')
    [ -n "$PULSE_SOURCE" ] || PULSE_SOURCE=$(pactl list sources short | awk '$2 ~ /^alsa_input\.pci/ {print $2; exit}');;
  esac
fi
export PULSE_SOURCE; echo "Микрофон: $PULSE_SOURCE"
export KAREN_MIC="${KAREN_MIC:-pulse}" KAREN_MIC_GAIN="${KAREN_MIC_GAIN:-auto}" KAREN_MIC_THRESHOLD="${KAREN_MIC_THRESHOLD:-auto}"
export KAREN_LANG="${KAREN_LANG:-ru}" KAREN_MODE="${KAREN_MODE:-real}" KAREN_MODE_FILE=/nonexistent
export KAREN_CLONE_URL="$CLONE" KAREN_WEB_DIR="$PWD/web" PYTHONUNBUFFERED=1
"$PY" -u Karen2.py 2> >(grep -vE '^(ALSA|Jack|jack|Cannot connect|JackShm)' >&2) & pids+=($!)
wait $!
