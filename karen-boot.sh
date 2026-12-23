#!/bin/bash
# Автозапуск Карен после включения Raspberry Pi (ярлык ~/.config/autostart/karen.desktop, ставит ./karen-boot.sh install).
# 1) свежий код с GitHub (если есть интернет), 2) связь с сайтом: колёса, лицо, игра, 3) голосовая Карен.
# Голос: KAREN_CLONE_URL в ~/.config/karen-robot.env (голос с ноутбука, см. karen-voice-for-robot.ps1).
cd "$(dirname "$(readlink -f "$0")")"
LOG="$HOME/.cache/karen-logs"; mkdir -p "$LOG"
if [ "$1" = "install" ]; then
  mkdir -p "$HOME/.config/autostart"
  cat > "$HOME/.config/autostart/karen.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Karen
Comment=Карен: голос, лицо, связь с сайтом
Exec=$PWD/karen-boot.sh
X-GNOME-Autostart-enabled=true
DESK
  echo "Автозапуск Карен включён: ~/.config/autostart/karen.desktop (выключить — удалить этот файл)"
  exit 0
fi
exec >>"$LOG/boot.log" 2>&1
# Рабочий стол запускает ярлык автозапуска дважды за секунду — вторая копия выходит сразу.
exec 9>"$LOG/boot.lock"; flock -n 9 || { echo "$(date '+%F %T') уже запускаюсь — вторая копия выходит"; exit 0; }
echo "=== $(date '+%F %T') запуск Карен"
# Микрофон INMP441 (karenmic). Не в ~/.asoundrc: его при каждом входе удаляет модуль громкости панели
# (libvolumepulse), проверено 23.12.2026. ALSA читает и ~/.config/alsa/asoundrc — его панель не трогает.
mkdir -p "$HOME/.config/alsa" && cp pi/asoundrc "$HOME/.config/alsa/asoundrc"
for i in $(seq 1 30); do   # ждём сеть (Wi-Fi поднимается после входа в систему)
  ip route | grep -q default && break; sleep 2
done
timeout 40 git pull --ff-only -q && echo "код: $(git log --oneline -1)" || echo "git pull не удался — запускаю то, что есть"
./karen-robot-start.sh
./karen-start.sh
