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
$env:COQUI_TOS_AGREED = "1"; $env:PYTHONUTF8 = "1"
$ff = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg*" -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1
if ($ff) { $env:PATH = "$($ff.DirectoryName);$env:PATH" }
$script:server = $null
# Сервер голоса. Сразу после включения Windows (Smart App Control) может заблокировать DLL torch, пока сеть
# не готова (25.12.2026: «Политика управления приложениями заблокировала shm.dll»), — тогда пробуем снова.
function Start-Clone {
  if (Test-Clone) { return }
  if ($script:server -and -not $script:server.HasExited) { return }   # ещё грузится (до ~1,5 мин)
  Write-Host "$(Get-Date -Format T) запускаю сервер голоса"
  $script:server = Start-Process $clonePy -ArgumentList "-u", "web\voice_clone_server.py" -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput "$log\voice.log" -RedirectStandardError "$log\voice.err.log"
}
for ($i = 0; $i -lt 30 -and -not (Test-Connection 8.8.8.8 -Count 1 -Quiet); $i++) { Start-Sleep 2 }   # ждём сеть
for ($i = 0; $i -lt 200 -and -not (Test-Clone); $i++) { Start-Clone; Start-Sleep 3 }
Write-Host "Голос: $(if (Test-Clone) { 'готов' } else { 'пока не поднялся, лог ' + $log + '\voice.err.log' })"
# Сторож: сервер упал (или не поднялся) — запускаем снова, пока работает туннель
$watch = Start-Job -ArgumentList $clone, $clonePy, $log, $PSScriptRoot, $env:PATH -ScriptBlock {
  param($clone, $clonePy, $log, $root, $path)
  Set-Location $root; $env:PATH = $path; $env:COQUI_TOS_AGREED = "1"; $env:PYTHONUTF8 = "1"; $p = $null
  while ($true) {
    Start-Sleep 20
    try { Invoke-WebRequest "$clone/health" -TimeoutSec 3 -UseBasicParsing | Out-Null; continue } catch {}
    if ($p -and -not $p.HasExited) { continue }
    Start-Sleep 10
    try { Invoke-WebRequest "$clone/health" -TimeoutSec 3 -UseBasicParsing | Out-Null; continue } catch {}
    $p = Start-Process $clonePy -ArgumentList "-u", "web\voice_clone_server.py" -WindowStyle Hidden -PassThru `
      -RedirectStandardOutput "$log\voice.log" -RedirectStandardError "$log\voice.err.log"
    Start-Sleep 90
  }
}
# Туннель: держим всегда; пропал Wi-Fi или Pi перезагрузился — подключаемся снова
while ($true) {
  Write-Host "$(Get-Date -Format T) туннель голоса -> $Pi"
  & ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 `
        -o ConnectTimeout=10 -R 5006:127.0.0.1:5005 $Pi
  Start-Sleep 5
}
