# Karen

Голосовой помощник «Карен» для Raspberry Pi: лицо с эмоциями в браузере, распознавание речи, ответы через агента LangChain + Gemini, голос — Fish Audio / клон XTTS / Gemini TTS / edge-tts.

## Две версии Карен
Переключаются кнопками вверху пульта (`/app`), действуют и на чат, и на голосовую Карен робота:
- **Настоящая Карен** — та самая Карен из «Губки Боба»: компьютер-жена Планктона из «Помойного ведра», сухой сарказм, мир Бикини Боттом.
- **Ассистент Карен** — простой вежливый голосовой помощник.

Промты — `web/karen_prompts.py`: на английском, по схеме Role → Behaviour → Answer format → Examples (few-shot). Карен знает, что она Карен из «Губки Боба» и жена Планктона, но собеседник для неё — гость, а не Планктон. Отвечает на языке собеседника (казахский, русский, английский).

## Мозг Карен (LangChain)
`web/karen_agent.py` — агент LangChain `create_agent` с моделью Gemini (`langchain-google-genai`) и встроенным поиском Google. Его используют сайт (`app.py`, ответ по предложениям) и голосовая Карен на роботе (`Karen2.py`). Модель — `KAREN_MODEL` (по умолчанию `gemini-3.5-flash-lite`). На роботе нужны пакеты: `pip install langchain==1.6.0 langchain-google-genai==4.6.0`. Кнопка **⏻** рядом выключает/включает Карен: она замолкает, голосовая Карен на роботе гаснет (лицо «сонная»), чат не отвечает до включения.

## Память
Код — `web/karen_memory.py`. Память есть только у **Ассистента Карен**; «Настоящая Карен» работает как раньше и ничего не запоминает. Ассистент помнит имя хозяина, его предпочтения, факты и историю разговоров (чат на сайте и реплики голосовой Карен робота).
- Команда в чате: «Запомни, что я люблю кофе», «Запомни, меня зовут Мирас» (English: “Remember that…”, қазақша: «Есіңе сақта…»). Карен отвечает сразу, без Gemini.
- В каждый запрос к Gemini идут имя, предпочтения, факты и последние 10 сообщений.
- Вкладка **Память** в пульте (`/app#memory`) показывает, что Карен помнит; кнопка «Очистить память» спрашивает подтверждение и пароль пульта.
- Хранится во внешнем Postgres: переменная `DATABASE_URL` в Render (таблицы создаются сами). Без неё или если база недоступна, Карен работает как раньше, а память живёт до перезапуска сайта; записи ждут в очереди и уходят в базу, когда она вернётся.
- Голосовая Карен на роботе (`Karen2.py`) пока память не читает: её разговоры только сохраняются в историю.

## Уведомления в Telegram
Код — `web/karen_alerts.py`. На каждую проблему одно сообщение и одно «всё в норме», когда она прошла.
- **Перегрев** (CPU выше 75 °C; снова — только после остывания ниже 70 °C) и **просадка питания** (`vcgencmd get_throttled`) — проверяет сам робот (`robot_agent.py`), даже без связи с сайтом.
- **Робот офлайн** (нет данных больше 30 секунд) — проверяет сайт.
- Бот: @BotFather → `/newbot` → токен; напишите боту любое сообщение, chat_id — в `https://api.telegram.org/bot<токен>/getUpdates` (`"chat":{"id":...}`).
- Переменные `TG_TOKEN` и `TG_CHAT_ID`: на роботе — в `~/.config/karen-robot.env`, на сайте — в Render. Без них или если Telegram недоступен, всё работает как раньше.
- Проверка: `cd ~/karen-github/web && set -a && . ~/.config/karen-robot.env && set +a && ~/karen-web-env/bin/python karen_alerts.py test`

## Голос (Gemini TTS)
Код — `web/karen_tts.py`. Тот же `GEMINI_API_KEY`, язык (казахский, русский, английский) Gemini узнаёт сам.
- **Настоящая Карен** — голос `Kore`, манера «deadpan, dry and sarcastic, flat monotone of a bored supercomputer» + «компьютерный» фильтр.
- **Ассистент Карен** — голос `Sulafat`, манера «calm and friendly», без фильтра.

Настройки: `KAREN_TTS_MODEL` (по умолчанию `gemini-3.8-flash-lite-tts` — быстрая; `gemini-3.8-flash-tts` — выразительнее), `KAREN_VOICE_REAL`, `KAREN_VOICE_ASSISTANT`, `KAREN_STYLE_REAL`, `KAREN_STYLE_ASSISTANT`, `KAREN_TTS=gemini` — включить голоса Gemini (по умолчанию прежний голос edge-tts, Светлана). При ошибке Gemini Карен говорит прежним голосом edge-tts.

## Голос Карен из Fish Audio (готовый голос из библиотеки)
«Настоящая Карен» по-русски и по-английски говорит готовым голосом Карен из библиотеки Fish Audio. Свой голос не создаётся и никуда не загружается.
- Ключ: fish.audio/app/api-keys → Create New Key → в Render переменная `FISH_API_KEY`.
- Голос по умолчанию — Karen Plankton (SpongeBob): https://fish.audio/m/05815a01811f423b80f7c6b852f649b1/. Другой голос — `KAREN_FISH_VOICE` (id из адреса fish.audio/m/<id>).
- Модель — `s3-pro-free` (бесплатная для тестов); `KAREN_FISH_MODEL=s3-pro` — платная.
- Проверить и сравнить голоса: страница `/voice` на сайте (пароль тот же, что у пульта).
- Казахский и «Ассистент Карен» говорят прежним голосом; казахский тоже голосом Fish: `KAREN_FISH_LANGS=ru,en,kk`.
- Робот: чтобы динамик робота говорил этим голосом, добавьте `FISH_API_KEY=...` в `~/.config/karen-robot.env`.

Если Fish Audio не отвечает, Карен говорит прежним голосом.

## Клонированный голос Карен (учебный проект, некоммерческое использование)
«Настоящая Карен» по-русски и по-английски может говорить голосом из образцов (XTTS-v2, лицензия CPML — только некоммерческое использование):
- `voices/ru/karen_reference_long.wav` — русский
- `voices/en/cbkitchen01dbb.wav`, `cbkitchen01dah.wav`, `cbkitchen01d3b.wav` — английский

По умолчанию русский говорит тембром оригинальной Карен из английских образцов (`KAREN_CLONE_REF_MAP="ru:en"`) — на слух это лучше русского образца; говорить русским образцом: `KAREN_CLONE_REF_MAP=""`.

Казахский и «Ассистент Карен» говорят прежним голосом (edge-tts / Gemini).

Модель тяжёлая (~2 ГБ), поэтому голос считает отдельный сервер `web/voice_clone_server.py` на мощном компьютере (не на Pi и не на бесплатном Render):
```bash
python3 -m venv ~/karen-clone-env
~/karen-clone-env/bin/pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
~/karen-clone-env/bin/pip install coqui-tts fastapi "uvicorn[standard]" faster-whisper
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
- `/voice` — проверка голоса Карен из Fish Audio: выбрать голос, написать фразу, послушать.

Схема: телефон → сайт (FastAPI на Render) ⇄ WebSocket ⇄ робот (`web/robot_agent.py` на Raspberry Pi). Робот подключается к сайту сам, поэтому работает за любым Wi‑Fi/хотспотом.

### Render
Build: `pip install -r requirements.txt` · Start: `python start.py` · Переменные:
- `GEMINI_API_KEY` — ключ Gemini
- `KAREN_PASSWORD` — пароль пульта
- `KAREN_MODE` — версия при старте: `assistant` (по умолчанию, с памятью) или `real`
- `ROBOT_TOKEN` — секрет для подключения робота (такой же, как на Pi)
- `FISH_API_KEY` — ключ Fish Audio для голоса Карен (необязательно, см. выше)
- `DATABASE_URL` — внешний Postgres для памяти Карен (необязательно, см. «Память»)
- `TG_TOKEN`, `TG_CHAT_ID` — Telegram-бот для уведомления «робот офлайн» (необязательно, см. «Уведомления»)

### Робот (Raspberry Pi)
`~/.config/karen-robot.env`:
```
KAREN_CLOUD=wss://karen-hzjj.onrender.com/ws/robot
ROBOT_TOKEN=<тот же, что на Render>
TG_TOKEN=<токен бота>      # необязательно: перегрев и питание в Telegram
TG_CHAT_ID=<ваш chat_id>
```
Запуск агента: `./karen-robot-start.sh` (лог: `~/.cache/karen-logs/robot.log`).
Окружение: `python3 -m venv --system-site-packages ~/karen-web-env && ~/karen-web-env/bin/pip install -r web/requirements.txt` (gpiozero берётся из системы).

Без интернета: `./karen-web-start.sh` запускает сайт прямо на роботе (`KAREN_ROBOT=1`), открыть `http://<адрес-робота>:8000`. Не запускайте одновременно с агентом и `kr.py` — они делят колёса.
