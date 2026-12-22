# Карен на ноутбуке с Windows: слух через системный микрофон, лицо в браузере, ответ Gemini.
# Голос: клонированный (XTTS), если сервер голоса запущен на http://127.0.0.1:5005, иначе запасной (edge-tts).
# Запуск:  powershell -ExecutionPolicy Bypass -File .\karen-laptop.ps1      Остановить: Ctrl+C
# Один раз: окружение  py -3.12 -m venv $HOME\karen-env  и  $HOME\karen-env\Scripts\pip install -r web\requirements.txt SpeechRecognition pyaudio onnxruntime numpy
#           ключ Gemini в $HOME\.config\karen-web.env строкой  GEMINI_API_KEY=...
#           ffmpeg:  winget install Gyan.FFmpeg
Set-Location $PSScriptRoot
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$envFile = Join-Path $HOME ".config\karen-web.env"
if (Test-Path $envFile) {
  Get-Content $envFile | Where-Object { $_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$' } | ForEach-Object {
    [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2].Trim('"', "'", ' '), "Process")
  }
}
if (-not $env:GEMINI_API_KEY) { Write-Host "Нет ключа Gemini: впишите GEMINI_API_KEY=... в $envFile"; exit 1 }
if (-not (Get-Command ffplay -ErrorAction SilentlyContinue)) {   # winget ставит ffmpeg, но PATH обновится только в новом окне
  $ff = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg*" -Recurse -Filter ffplay.exe -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($ff) { $env:PATH = "$($ff.DirectoryName);$env:PATH" } else { Write-Host "Нет ffplay: winget install Gyan.FFmpeg"; exit 1 }
}
$py = if ($env:KAREN_PY) { $env:KAREN_PY } else { Join-Path $HOME "karen-env\Scripts\python.exe" }

# Клонированный голос (XTTS на видеокарте): если сервер не запущен, а окружение $HOME\karen-clone-env есть — запускаем
$clone = "http://127.0.0.1:5005"; $voice = $null
function Test-Clone { try { Invoke-WebRequest "$clone/health" -TimeoutSec 2 -UseBasicParsing | Out-Null; $true } catch { $false } }
$clonePy = if ($env:KAREN_CLONE_PY) { $env:KAREN_CLONE_PY } else { Join-Path $HOME "karen-clone-env\Scripts\python.exe" }
if (-not (Test-Clone) -and (Test-Path $clonePy)) {
  $log = Join-Path $HOME ".cache\karen-logs"; New-Item -ItemType Directory -Force $log | Out-Null
  $env:COQUI_TOS_AGREED = "1"
  if (Test-Path "$HOME\.cache\huggingface\hub\models--tts-hub--XTTS-v2") { $env:HF_HUB_OFFLINE = "1" }
  $voice = Start-Process $clonePy -ArgumentList "-u", "web\voice_clone_server.py" -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput "$log\voice.log" -RedirectStandardError "$log\voice.err.log"
  Write-Host -NoNewline "Жду голос Карен (первый раз модель качается ~2 ГБ, потом грузится ~30 с)"
  for ($i = 0; $i -lt 300 -and -not $voice.HasExited -and -not (Test-Clone); $i++) { Write-Host -NoNewline "."; Start-Sleep 2 }
  Write-Host
}
if (Test-Clone) { $env:KAREN_CLONE_URL = $clone; Write-Host "Голос: клонированный ($clone)" }
else { Write-Host "Голос: запасной (сервер клонированного голоса не запущен, лог: $HOME\.cache\karen-logs\voice.err.log)" }

# Сайт-пульт локально (http://127.0.0.1:8000/app): чат, пульт, крестики-нолики. «Роботом» для сайта служит сам Karen2.py:
# езду показывает стрелкой на лице, доску игры рисует поверх лица. KAREN_SITE_URL=... — подключиться к другому сайту.
$site = $null
if (-not $env:KAREN_SITE_URL) {
  $env:ROBOT_TOKEN = [guid]::NewGuid().ToString("N"); $env:KAREN_PASSWORD = ""; $env:KAREN_ROBOT = ""
  if (-not $env:KAREN_MODE) { $env:KAREN_MODE = "real" }
  $log = Join-Path $HOME ".cache\karen-logs"; New-Item -ItemType Directory -Force $log | Out-Null
  $site = Start-Process $py -ArgumentList "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", "8000" -WorkingDirectory (Join-Path $PWD "web") `
    -WindowStyle Hidden -PassThru -RedirectStandardOutput "$log\site.log" -RedirectStandardError "$log\site.err.log"
  $env:KAREN_SITE_URL = "http://127.0.0.1:8000"
  for ($i = 0; $i -lt 30; $i++) { try { Invoke-WebRequest "$env:KAREN_SITE_URL/api/game" -TimeoutSec 2 -UseBasicParsing | Out-Null; break } catch { Start-Sleep 1 } }
  Write-Host "Сайт-пульт: $env:KAREN_SITE_URL/app  (игра: /app#game)"
}
$env:KAREN_SIMULATE_ROBOT = "1"

# Лицо: страница читает состояние.json, которое пишет Karen2.py рядом с собой
$face = Start-Process $py -ArgumentList "-m", "http.server", "8766", "--bind", "127.0.0.1" -WindowStyle Hidden -PassThru
Start-Sleep 1
Start-Process 'http://127.0.0.1:8766/%D0%9B%D0%B8%D1%86%D0%BE%20%D0%9A%D0%B0%D1%80%D0%B5%D0%BD.backup3.html?v=wave'
if ($site) { Start-Process "$env:KAREN_SITE_URL/app#game" }

foreach ($kv in @{ KAREN_MIC = "default"; KAREN_MIC_GAIN = "auto"; KAREN_MIC_THRESHOLD = "auto"; KAREN_LANG = "ru"; KAREN_MODE = "real"; KAREN_PAUSE = "0.5" }.GetEnumerator()) {
  if (-not [Environment]::GetEnvironmentVariable($kv.Key)) { [Environment]::SetEnvironmentVariable($kv.Key, $kv.Value, "Process") }
}
$env:KAREN_MODE_FILE = Join-Path $PWD "нет-такого-файла"; $env:KAREN_WEB_DIR = Join-Path $PWD "web"; $env:PYTHONUNBUFFERED = "1"; $env:PYTHONUTF8 = "1"
try { & $py -u Karen2.py }
finally {
  Stop-Process -Id $face.Id -ErrorAction SilentlyContinue
  if ($site) { Stop-Process -Id $site.Id -ErrorAction SilentlyContinue }
  if ($voice) { Stop-Process -Id $voice.Id -ErrorAction SilentlyContinue }
}
