"""Уведомления Карен в Telegram: робот офлайн, перегрев, просадка питания.

Где что проверяется:
  робот (robot_agent.py)  — перегрев CPU и просадка питания (vcgencmd get_throttled): работает, даже когда нет связи с сайтом;
  сайт  (app.py)          — робот офлайн: нет данных от робота больше 30 секунд (сам робот этого сообщить не может).

На каждую проблему — одно сообщение и одно «всё в норме», когда она прошла; повторов нет.
Токен и чат — только из переменных окружения TG_TOKEN и TG_CHAT_ID. Если их нет или Telegram
недоступен, уведомления просто не уходят: робот и сайт работают как обычно.

Проверить настройку: TG_TOKEN=... TG_CHAT_ID=... python karen_alerts.py test
"""
import os, sys, json, time, queue, threading, urllib.request, urllib.parse

TOKEN = os.environ.get("TG_TOKEN", "").strip()
CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()

OFFLINE_AFTER = 30      # секунд без данных -> «робот офлайн»
HOT_ABOVE = 75.0        # °C -> «перегрев»
COOL_BELOW = 70.0       # °C -> «остыл», и только после этого перегрев сообщается снова
POWER_OK_FOR = 60       # секунд нормального питания подряд -> «питание в норме» (короткие скачки не спамят)
RETRY_FOR = 600         # сколько секунд пытаться доставить сообщение, если нет интернета / Telegram недоступен

UNDERVOLTAGE_NOW = 0x1        # биты vcgencmd get_throttled
UNDERVOLTAGE_OCCURRED = 0x10000


def log(*a):
    print(time.strftime("%H:%M:%S"), "[telegram]", *a, flush=True)


class Telegram:
    """Отправка в фоне, по очереди, с повторами. Никогда не бросает исключений наружу."""

    def __init__(self, token=TOKEN, chat_id=CHAT_ID, api="https://api.telegram.org"):
        self.token, self.chat_id, self.api = token, chat_id, api
        self.q = queue.Queue(100)
        self.sent = 0
        self.last_error = ""
        if self.configured:
            threading.Thread(target=self._worker, daemon=True, name="karen-telegram").start()

    @property
    def configured(self):
        return bool(self.token and self.chat_id)

    def send(self, text):
        log(text.replace("\n", " "))
        if not self.configured:
            return
        try:
            self.q.put_nowait((time.time(), text))
        except queue.Full:
            log("очередь сообщений переполнена, сообщение пропущено")

    def _post(self, text):
        data = urllib.parse.urlencode({"chat_id": self.chat_id, "text": text}).encode()
        req = urllib.request.Request(f"{self.api}/bot{self.token}/sendMessage", data=data)
        with urllib.request.urlopen(req, timeout=15) as r:
            if not json.loads(r.read() or b"{}").get("ok"):
                raise RuntimeError("Telegram ответил ok=false")

    def _worker(self):
        while True:
            queued_at, text = self.q.get()
            delay = 5
            while True:
                try:
                    self._post(text)
                    self.sent += 1
                    self.last_error = ""
                    break
                except Exception as e:
                    # в лог — только вид ошибки и код: адрес запроса содержит токен
                    code = getattr(e, "code", "")
                    self.last_error = f"{type(e).__name__} {code}".strip()
                    if code in (400, 401, 403, 404):   # неверный токен / chat_id — повтор не поможет
                        log("Telegram отклонил сообщение:", self.last_error, "— проверь TG_TOKEN и TG_CHAT_ID")
                        break
                    if time.time() - queued_at > RETRY_FOR:
                        log("не удалось отправить, сообщение пропущено:", self.last_error)
                        break
                    time.sleep(delay)
                    delay = min(delay * 2, 60)


def _minutes(sec):
    sec = int(sec)
    return f"{sec} с" if sec < 60 else f"{sec // 60} мин {sec % 60} с" if sec < 3600 else f"{sec // 3600} ч {sec % 3600 // 60} мин"


class HealthAlerts:
    """Перегрев и просадка питания. Вызывается на роботе каждые несколько секунд."""

    def __init__(self, send):
        self.send = send
        self.hot = False
        self.low_power = False
        self.power_ok_since = None
        self.boot_reported = None   # время загрузки, для которой уже сообщили о «была просадка»

    def update(self, cpu_temp, throttled, uptime=None, now=None):
        now = time.time() if now is None else now
        if cpu_temp is not None:
            if not self.hot and cpu_temp > HOT_ABOVE:
                self.hot = True
                self.send(f"🔥 Карен перегрелась: процессор {cpu_temp:.1f} °C (порог {HOT_ABOVE:.0f} °C). "
                          "Проверь вентилятор и не закрыт ли корпус.")
            elif self.hot and cpu_temp < COOL_BELOW:
                self.hot = False
                self.send(f"✅ Карен остыла: {cpu_temp:.1f} °C.")
        if throttled is None:
            return
        boot = round((now - uptime) / 120) if uptime is not None else None   # «какая загрузка», с запасом ±1 мин
        if throttled & UNDERVOLTAGE_NOW:
            self.power_ok_since = None
            if not self.low_power:
                self.low_power = True
                self.boot_reported = boot
                self.send("⚡ Просадка питания у Карен: Raspberry Pi получает меньше 5 В. "
                          "Нужен блок питания 5 В / 5 А (27 Вт) и короткий толстый кабель.")
        else:
            if self.low_power:
                if self.power_ok_since is None:
                    self.power_ok_since = now
                elif now - self.power_ok_since >= POWER_OK_FOR:
                    self.low_power = False
                    self.power_ok_since = None
                    self.send("✅ Питание Карен снова в норме.")
            elif throttled & UNDERVOLTAGE_OCCURRED and boot is not None and boot != self.boot_reported:
                # просадка была между проверками (короткая) — одно сообщение на загрузку робота
                self.boot_reported = boot
                self.send("⚡ У Карен была кратковременная просадка питания (с момента включения). "
                          "Блок питания на пределе: нужен 5 В / 5 А (27 Вт).")


class OfflineAlert:
    """Робот офлайн: нет данных больше OFFLINE_AFTER секунд. Вызывается на сайте."""

    def __init__(self, send):
        self.send = send
        self.last_seen = 0.0
        self.offline = False

    def seen(self, now=None):
        now = time.time() if now is None else now
        if self.offline:
            self.offline = False
            self.send(f"✅ Карен снова в сети (не было связи {_minutes(now - self.last_seen)}).")
        self.last_seen = now

    def check(self, now=None):
        now = time.time() if now is None else now
        if self.last_seen and not self.offline and now - self.last_seen > OFFLINE_AFTER:
            self.offline = True
            self.send(f"📴 Карен офлайн: нет данных от робота больше {OFFLINE_AFTER} секунд. "
                      "Проверь питание и Wi-Fi робота.")


if __name__ == "__main__":
    if sys.argv[1:] != ["test"]:
        sys.exit("Использование: TG_TOKEN=... TG_CHAT_ID=... python karen_alerts.py test")
    tg = Telegram()
    if not tg.configured:
        sys.exit("Не заданы TG_TOKEN и/или TG_CHAT_ID")
    try:
        tg._post("👋 Проверка: уведомления Карен работают.")
        print("Отправлено — проверь Telegram.")
    except Exception as e:
        sys.exit(f"Не отправилось: {type(e).__name__} {getattr(e, 'code', '')} — проверь TG_TOKEN и TG_CHAT_ID "
                 "и что ты написал боту хотя бы одно сообщение.")
