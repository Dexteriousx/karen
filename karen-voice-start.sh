#!/bin/bash
# Сервер клонированного голоса Карен (XTTS-v2). Запускать на мощном компьютере, не на Pi.
# Потом на сайте/роботе: KAREN_CLONE_URL=http://<адрес этого компьютера>:5005
cd "$(dirname "$0")"
export COQUI_TOS_AGREED=1
# секрет сервера (KAREN_CLONE_TOKEN): сервер слушает сеть, без секрета голосом мог бы пользоваться кто угодно в Wi-Fi
[ -f "$HOME/.config/karen-voice.env" ] && { set -a; . "$HOME/.config/karen-voice.env"; set +a; }
# модель уже скачана: не ходить в интернет при старте (через хотспот проверка Hugging Face зависала)
[ -d "$HOME/.cache/huggingface/hub/models--tts-hub--XTTS-v2" ] && export HF_HUB_OFFLINE=1
# Код выхода 3 — видеокарта потеряла модель (после сна ноутбука): поднимаем сервер заново.
# Код 4 — видеокарта не завелась при старте: на процессоре голос слишком медленный, ждём её.
while true; do
  "${KAREN_CLONE_PY:-$HOME/karen-clone-env/bin/python}" web/voice_clone_server.py
  code=$?
  if [ "$code" -eq 4 ]; then   # видеокарта не завелась (после сна): ждём и пробуем снова (Карен пока молчит)
    echo "Видеокарта не завелась, пробую снова через 20 с..."; sleep 20; continue
  fi
  [ "$code" -eq 3 ] || exit "$code"
  echo "Перезапуск сервера голоса..."; sleep 2
done
