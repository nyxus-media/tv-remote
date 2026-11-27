param(
    [switch]$RetireLegacyTimer
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$vbsPath = Join-Path $projectRoot "launch_tv_remote.vbs"
$startupDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup"
$shortcutPath = Join-Path $startupDir "TVRemote.lnk"

if (-not (Test-Path $vbsPath)) {
    throw "Launcher not found at $vbsPath"
}

$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($shortcutPath)
$sc.TargetPath = "wscript.exe"
$sc.Arguments = "`"$vbsPath`" --minimized"
$sc.WorkingDirectory = $projectRoot
$sc.Description = "TV Remote Tray Companion & Power-Off Timer"
$sc.Save()

Write-Host "Installed Startup shortcut: $shortcutPath"

if ($RetireLegacyTimer) {
    $legacyShortcut = Join-Path $startupDir "SonyTVSleepTimer.lnk"
    if (Test-Path $legacyShortcut) {
        $backupDir = Join-Path $env:APPDATA "TVRemote\legacy_backup"
        New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
        $backupPath = Join-Path $backupDir "SonyTVSleepTimer.lnk"
        Move-Item -Path $legacyShortcut -Destination $backupPath -Force
        Write-Host "Moved legacy Startup shortcut to backup (nothing deleted): $backupPath"
    } else {
        Write-Host "Legacy Startup shortcut not found in Startup folder."
    }

    $legacyProcs = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object { $_.CommandLine -like "*tv_sleep_timer.py*" }
    foreach ($proc in $legacyProcs) {
        Stop-Process -Id $proc.ProcessId -Force
        Write-Host "Stopped legacy tv_sleep_timer.py process (PID $($proc.ProcessId))."
    }
}
