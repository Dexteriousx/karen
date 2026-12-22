# Голос Карен для робота: сервер клонированного голоса (XTTS) на видеокарте ноутбука + туннель SSH на Raspberry Pi.
# На Pi голос доступен как http://127.0.0.1:5006 (в ~/.config/karen-robot.env: KAREN_CLONE_URL=http://127.0.0.1:5006).
# Порт в брандмауэре Windows открывать не нужно: ноутбук сам подключается к Pi по SSH (вход по ключу).
# Запуск:   powershell -ExecutionPolicy Bypass -File .\karen-voice-for-robot.ps1
# При входе в Windows сам:   ... -File .\karen-voice-for-robot.ps1 -Install    (убрать: -Uninstall)
param([switch]$Install, [switch]$Uninstall, [string]$Pi = "ws@raspberrypi.local")
Set-Location $PSScriptRoot
$startup = Join-Path ([Environment]::GetFolderPath("Startup")) "Karen voice for robot.cmd"
if ($Uninstall) { Remove-Item $startup -ErrorAction SilentlyContinue; Write-Host "Автозапуск убран"; exit 0 }
if ($Install) {
  Set-Content -Encoding ASCII $startup "@start `"`" /min powershell -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Pi $Pi"
  Write-Host "Автозапуск при входе в Windows: $startup"; exit 0
}
$log = Join-Path $HOME ".cache\karen-logs"; New-Item -ItemType Directory -Force $log | Out-Null
$clone = "http://127.0.0.1:5005"
function Test-Clone { try { Invoke-WebRequest "$clone/health" -TimeoutSec 2 -UseBasicParsing | Out-Null; $true } catch { $false } }
$clonePy = if ($env:KAREN_CLONE_PY) { $env:KAREN_CLONE_PY } else { Join-Path $HOME "karen-clone-env\Scripts\python.exe" }
if (-not (Test-Clone)) {
  $env:COQUI_TOS_AGREED = "1"; $env:PYTHONUTF8 = "1"
  if (Test-Path "$HOME\.cache\huggingface\hub\models--tts-hub--XTTS-v2") { $env:HF_HUB_OFFLINE = "1" }
  $ff = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg*" -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($ff) { $env:PATH = "$($ff.DirectoryName);$env:PATH" }
  Start-Process $clonePy -ArgumentList "-u", "web\voice_clone_server.py" -WindowStyle Hidden `
    -RedirectStandardOutput "$log\voice.log" -RedirectStandardError "$log\voice.err.log" | Out-Null
  for ($i = 0; $i -lt 150 -and -not (Test-Clone); $i++) { Start-Sleep 2 }
}
Write-Host "Голос: $(if (Test-Clone) { 'готов' } else { 'не поднялся, лог ' + $log + '\voice.err.log' })"
# Туннель: держим всегда; пропал Wi-Fi или Pi перезагрузился — подключаемся снова
while ($true) {
  Write-Host "$(Get-Date -Format T) туннель голоса -> $Pi"
  & ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 `
        -o ConnectTimeout=10 -R 5006:127.0.0.1:5005 $Pi
  Start-Sleep 5
}
