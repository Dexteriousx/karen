# Karen

Голосовой помощник «Карен» для Raspberry Pi: лицо с эмоциями в браузере, распознавание речи, ответы и голос через Gemini (Gemini TTS; запасной голос — edge-tts).

## Две версии Карен
Переключаются кнопками вверху пульта (`/app`), действуют и на чат, и на голосовую Карен робота:
- **Настоящая Карен** — та самая Карен из «Губки Боба»: компьютер-жена Планктона из «Помойного ведра», сухой сарказм, мир Бикини Боттом.
- **Ассистент Карен** — простой вежливый голосовой помощник.

Промты — `web/karen_prompts.py`. Кнопка **⏻** рядом выключает/включает Карен: она замолкает, голосовая Карен на роботе гаснет (лицо «сонная»), чат не отвечает до включения.

## Голос (Gemini TTS)
Код — `web/karen_tts.py`. Тот же `GEMINI_API_KEY`, язык (казахский, русский, английский) Gemini узнаёт сам.
- **Настоящая Карен** — голос `Kore`, манера «deadpan, dry and sarcastic, flat monotone of a bored supercomputer» + «компьютерный» фильтр.
- **Ассистент Карен** — голос `Sulafat`, манера «calm and friendly», без фильтра.

Настройки: `KAREN_TTS_MODEL` (по умолчанию `gemini-3.8-flash-lite-tts` — быстрая; `gemini-3.8-flash-tts` — выразительнее), `KAREN_VOICE_REAL`, `KAREN_VOICE_ASSISTANT`, `KAREN_STYLE_REAL`, `KAREN_STYLE_ASSISTANT`, `KAREN_TTS=gemini` — включить голоса Gemini (по умолчанию прежний голос edge-tts, Светлана). При ошибке Gemini Карен говорит прежним голосом edge-tts.

## Клонированный голос Карен (учебный проект, некоммерческое использование)
«Настоящая Карен» по-русски и по-английски может говорить голосом из образцов (XTTS-v2, лицензия CPML — только некоммерческое использование):
- `voices/ru/karen_reference_long.wav` — русский
- `voices/en/cbkitchen01dbb.wav`, `cbkitchen01dah.wav`, `cbkitchen01d3b.wav` — английский

Казахский и «Ассистент Карен» говорят прежним голосом (edge-tts / Gemini).

Модель тяжёлая (~2 ГБ), поэтому голос считает отдельный сервер `web/voice_clone_server.py` на мощном компьютере (не на Pi и не на бесплатном Render):
```bash
python3 -m venv ~/karen-clone-env
~/karen-clone-env/bin/pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
~/karen-clone-env/bin/pip install coqui-tts fastapi "uvicorn[standard]"
./karen-voice-start.sh          # порт 5005, проверка: curl http://localhost:5005/health
```
Потом там, где работает Карен (робот, Karen2.py, сайт), задайте `KAREN_CLONE_URL=http://<адрес компьютера>:5005` (и `KAREN_CLONE_TOKEN`, если он задан у сервера). Сайту на Render нужен публичный адрес — например `cloudflared tunnel --url http://localhost:5005`. Если сервер недоступен, Карен говорит прежним голосом.

## Файлы
- `Karen2.py` — голос и «мозг» (распознавание речи, Gemini, синтез голоса); берёт `karen_tts.py` и `karen_prompts.py` из `web/` рядом или из `~/karen-github/web`
- `kr.py` — вариант с управлением моторами (gpiozero)
- `Лицо Карен.backup3.html` — лицо Карен (открывается в браузере)
- `karen-start.sh` — запуск всего: сервер, лицо на весь экран, голос

## Ключ API
Ключ не хранится в коде. Перед запуском задайте его:
```bash
export GEMINI_API_KEY="ваш_ключ"
```

## IoT-сайт (`web/`)
Сайт на Render: https://karen-hzjj.onrender.com
- `/` — презентация проекта (возможности, схема, железо, живой статус робота)
- `/app` — пульт по паролю: чат с Карен (голос/текст), езда, эмоции на экране робота, «сказать через робота», вкл/выкл голосовой Карен, датчики, журнал событий. Вкладку можно открыть ссылкой: `/app#drive`, `/app#sensors`.

Схема: телефон → сайт (FastAPI на Render) ⇄ WebSocket ⇄ робот (`web/robot_agent.py` на Raspberry Pi). Робот подключается к сайту сам, поэтому работает за любым Wi‑Fi/хотспотом.

### Render
Build: `pip install -r requirements.txt` · Start: `python start.py` · Переменные:
- `GEMINI_API_KEY` — ключ Gemini
- `KAREN_PASSWORD` — пароль пульта
- `KAREN_MODE` — версия при старте: `real` (по умолчанию) или `assistant`
- `ROBOT_TOKEN` — секрет для подключения робота (такой же, как на Pi)

### Робот (Raspberry Pi)
`~/.config/karen-robot.env`:
```
KAREN_CLOUD=wss://karen-hzjj.onrender.com/ws/robot
ROBOT_TOKEN=<тот же, что на Render>
```
Запуск агента: `./karen-robot-start.sh` (лог: `~/.cache/karen-logs/robot.log`).
Окружение: `python3 -m venv --system-site-packages ~/karen-web-env && ~/karen-web-env/bin/pip install -r web/requirements.txt` (gpiozero берётся из системы).

Без интернета: `./karen-web-start.sh` запускает сайт прямо на роботе (`KAREN_ROBOT=1`), открыть `http://<адрес-робота>:8000`. Не запускайте одновременно с агентом и `kr.py` — они делят колёса.
