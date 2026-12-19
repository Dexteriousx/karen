#!/bin/bash
# Остановить Карен: голос/слух, лицо, веб-сервер лица, клонированный голос.
systemctl --user stop karen karen-face karen-face-http karen-voice-clone 2>/dev/null
echo "Карен остановлена."
