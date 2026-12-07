#!/bin/bash
# Сервер клонированного голоса Карен (XTTS-v2). Запускать на мощном компьютере, не на Pi.
# Потом на сайте/роботе: KAREN_CLONE_URL=http://<адрес этого компьютера>:5005
cd "$(dirname "$0")"
export COQUI_TOS_AGREED=1
exec "${KAREN_CLONE_PY:-$HOME/karen-clone-env/bin/python}" web/voice_clone_server.py
