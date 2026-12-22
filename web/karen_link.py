"""Связь голосовой Карен (Karen2.py) с сайтом-пультом (app.py).

голос → Karen2.py ──HTTP──► сайт (app.py) ──WebSocket /ws/robot──► робот (моторы, лицо, голос)
                              ▲
             пульт / игра на сайте

* Голосовые команды «чуть-чуть вперёд», «покружись», «давай сыграем в крестики-нолики», «центр» Karen2
  отправляет на сайт (/api/drive, /api/game/*): сайт ведёт игру и передаёт команды роботу.
* KAREN_SIMULATE_ROBOT=1 (ноутбук): «роботом» служит сам Karen2 — подключается к /ws/robot,
  езду показывает на экране (стрелка поверх лица), доску игры рисует поверх лица, реплики говорит голосом.
* На Raspberry Pi адрес сайта берётся из ~/.config/karen-robot.env (KAREN_CLOUD, KAREN_PASSWORD) — тот же сайт,
  к которому подключён robot_agent.py, поэтому голосовые команды едут на настоящих моторах.
* Без сайта игра и езда идут прямо здесь, только на экране.

Экран: файл экран.json рядом с состояние.json — {"игра": {...}, "движение": {...}}; его читает страница лица.
"""
import asyncio
import json
import os
import threading
import time
import urllib.request

import karen_commands
import karen_game


def _robot_env():
    """На Raspberry Pi адрес сайта и пароль лежат в ~/.config/karen-robot.env (его читает и robot_agent.py)."""
    env = {}
    try:
        with open(os.path.expanduser("~/.config/karen-robot.env"), encoding="utf-8") as f:
            for line in f:
                key, eq, value = line.strip().partition("=")
                if eq and not key.startswith("#"):
                    env[key.strip()] = value.strip().strip("'\"")
    except OSError:
        pass
    return env


_env = _robot_env()
_cloud = _env.get("KAREN_CLOUD", "")   # wss://<сайт>/ws/robot
SITE = (os.environ.get("KAREN_SITE_URL") or (_cloud.replace("wss://", "https://").replace("ws://", "http://").rsplit("/ws/", 1)[0]
                                             if _cloud else "")).rstrip("/")
PASSWORD = os.environ.get("KAREN_PASSWORD") or _env.get("KAREN_PASSWORD", "")
TOKEN = os.environ.get("ROBOT_TOKEN") or _env.get("ROBOT_TOKEN", "")   # на Pi — из karen-robot.env
SIMULATE = os.environ.get("KAREN_SIMULATE_ROBOT", "") == "1"


class Link:
    def __init__(self, state_file, say, set_face):
        self.screen_file = os.path.join(os.path.dirname(os.path.abspath(state_file)), "экран.json")
        self.say, self.set_face = say, set_face
        self.screen = {}
        self.game = karen_game.Game()        # своя игра — только если сайта нет
        self.game_active = False             # идёт ли игра (по последнему состоянию с сайта)
        self.voiced = {}                     # реплики, уже сказанные голосом сразу (не повторять из сайта)
        self.lines = []                      # heard/said для журнала сайта
        self.lock = threading.RLock()
        self.online = False
        self._write_screen()
        if SITE and SIMULATE and TOKEN:
            threading.Thread(target=lambda: asyncio.run(self._robot_loop()), daemon=True).start()

    # ---------- экран ----------
    def _write_screen(self):
        tmp = self.screen_file + ".tmp"
        with self.lock:   # пишут два потока: голос и связь с сайтом
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.screen, f, ensure_ascii=False)
                for _ in range(10):   # на Windows страница лица может держать файл открытым
                    try:
                        os.replace(tmp, self.screen_file)
                        break
                    except PermissionError:
                        time.sleep(0.02)
            except OSError as e:
                print("Ошибка записи экрана:", e)

    def show_game(self, state):
        self.game_active = bool(state.get("active"))
        with self.lock:
            self.screen["игра"] = state
        self._write_screen()

    def show_motion(self, left, right, seconds):
        if (left, right) != getattr(self, "_last_move", None):   # кнопка пульта повторяет команду 7 раз в секунду
            print(f"(езда: левое {left:+.2f}, правое {right:+.2f}, {seconds:.1f} с)")
        self._last_move = (left, right)
        with self.lock:
            self.screen["движение"] = {"left": round(left, 2), "right": round(right, 2), "start": time.time(), "until": time.time() + seconds}
        self._write_screen()

    # ---------- HTTP к сайту ----------
    def _post(self, path, body):
        req = urllib.request.Request(SITE + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "x-karen-password": PASSWORD,
                                              "x-robot-token": TOKEN})
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read() or b"{}")

    def _speak(self, text):
        if text:
            self.voiced[text] = time.time()
            self.say(text)

    # ---------- голосовые команды ----------
    def handle_voice(self, text):
        """True — команда выполнена (Gemini не спрашиваем)."""
        cmd = karen_commands.game_command(text, self.game_active)
        if cmd:
            return self._game(*cmd)
        drive = karen_commands.drive_command(text)
        if drive:
            return self._drive(*drive, label=text)
        return False

    def _local_drive(self, l, r, secs):
        """На роботе: прямо агенту колёс (robot_agent.py, 127.0.0.1:8770) — без сайта и интернета.
        None — агента рядом нет (ноутбук), иначе текст ошибки или ""."""
        import socket
        msg = {"type": "drive", "left": l, "right": r, "seconds": secs} if (l or r) else {"type": "stop"}
        try:
            with socket.create_connection(("127.0.0.1", 8770), timeout=2) as s:
                s.sendall((json.dumps(msg) + "\n").encode())
                reply = s.makefile().readline().strip()
        except OSError:
            return None
        return "" if reply == "ok" else reply

    def _drive(self, l, r, secs, answer, label=""):
        local = self._local_drive(l, r, secs)
        if local is not None:   # мы на роботе
            if local:
                print("Колёса:", local)
                self._speak("Колёса не отвечают.")
            else:
                self.show_motion(l, r, secs if (l or r) else 0)
                self._speak(answer)
            return True
        if SITE:
            try:
                if l or r:
                    self._post("/api/drive", {"left": l, "right": r, "seconds": secs, "label": f"Голос: {label}"})
                else:
                    self._post("/api/stop", {})
            except Exception as e:
                print("Сайт не принял команду езды:", e)
                if not SIMULATE:
                    self._speak("Связи с телом нет.")
                    return True
        if not SITE or (not self.online and SIMULATE):   # сайта нет или он не передаст нам — показываем сами
            self.show_motion(l, r, secs if (l or r) else 0)
        self._speak(answer)
        return True

    def _game(self, action, cell=None):
        if SITE:
            try:
                if action == "new":
                    res = self._post("/api/game/new", {"karen_first": False, "source": "голос"})
                elif action == "stop":
                    res = self._post("/api/game/stop", {})
                else:
                    res = self._post("/api/game/move", {"cell": cell, "source": "голос"})
                self.show_game(res.get("game") or {})   # игра — только на экране, без озвучки (голос медленный)
                return True
            except Exception as e:
                print("Сайт не принял ход, играю сама:", e)
        if action == "new":
            msg = self.game.new()
        elif action == "stop":
            msg = self.game.stop()
        else:
            msg = self.game.move(cell)[1]
        self.show_game(self.game.state())
        return True

    def line(self, kind, text):
        """«heard» / «said» — в журнал сайта (только когда мы сами робот)."""
        if self.online:
            self.lines.append((kind, text))

    # ---------- имитация робота (ноутбук) ----------
    async def _robot_loop(self):
        import websockets
        url = ("wss://" if SITE.startswith("https") else "ws://") + SITE.split("://", 1)[1] + "/ws/robot"
        while True:
            try:
                async with websockets.connect(url, additional_headers={"X-Robot-Token": TOKEN},
                                              ping_interval=20, ping_timeout=20, open_timeout=30) as ws:
                    self.online = True
                    print("(подключилась к сайту как робот:", SITE + ")")
                    await ws.send(json.dumps({"type": "hello", "name": "Карен (ноутбук)", "hostname": "ноутбук"},
                                             ensure_ascii=False))
                    tasks = [asyncio.create_task(self._telemetry(ws)), asyncio.create_task(self._send_lines(ws))]
                    try:
                        async for raw in ws:
                            try:
                                self._on_message(json.loads(raw))
                            except Exception as e:
                                print("Ошибка команды с сайта:", e)
                    finally:
                        for t in tasks:
                            t.cancel()
            except Exception as e:
                print("Сайт недоступен, переподключусь:", type(e).__name__, e)
            self.online = False
            await asyncio.sleep(5)

    async def _telemetry(self, ws):
        while True:
            await ws.send(json.dumps({"type": "telemetry", "data": {
                "motors": True, "simulated": True, "karen_voice": True, "karen_on": True,
                "face": self.screen.get("лицо", "обычное")}}, ensure_ascii=False))
            await asyncio.sleep(2)

    async def _send_lines(self, ws):
        while True:
            while self.lines:
                kind, text = self.lines.pop(0)
                await ws.send(json.dumps({"type": kind, "text": text}, ensure_ascii=False))
            await asyncio.sleep(0.3)

    def _on_message(self, msg):
        t = msg.get("type")
        if t == "drive":
            secs = float(msg.get("seconds") or 0.6)   # кнопки пульта шлют без секунд — короткий шаг
            self.show_motion(float(msg.get("left", 0)), float(msg.get("right", 0)), secs)
        elif t == "stop":
            self.show_motion(0, 0, 0)
        elif t == "face":
            self.screen["лицо"] = msg.get("face", "обычное")
            self.set_face(self.screen["лицо"])
        elif t == "say":
            text = str(msg.get("text", ""))
            if time.time() - self.voiced.pop(text, 0) > 15:   # уже сказали сами сразу после голосовой команды
                self.say(text)
        elif t == "game":
            self.show_game(msg.get("game") or {})
