<#
.SYNOPSIS
  Update the N7500 server on the N1 box over Tailscale, from any network.

.DESCRIPTION
  Backs up the live files, pushes the working tree to N1, restarts only the web
  service and verifies /api/system. Requires adb over TCP to the N1 MagicDNS name
  (default n7500-n1:5555) and this machine logged into the same tailnet.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File deploy/n1-update.ps1 -DryRun
  powershell -ExecutionPolicy Bypass -File deploy/n1-update.ps1
#>
[CmdletBinding()]
param(
  [string]$Serial = 'n7500-n1:5555',
  [string]$Adb = '',
  [string[]]$Files = @(),
  [switch]$SkipBackup,
  [switch]$NoRestart,
  [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$serverDir = Join-Path $root 'server'
$remote = '/data/n7500-server/rootfs/opt/n7500/app/server'
$staging = '/data/local/tmp/n7500-update'
$script:adbPath = ''

function Find-Adb {
  if ($Adb) {
    if (-not (Test-Path $Adb)) { throw "adb not found at $Adb" }
    return (Resolve-Path $Adb).Path
  }
  $cmd = Get-Command adb -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  foreach ($candidate in @(
      'C:\Users\Zhang minjun\Documents\Codex\2026-12-04\new-chat\work\platform-tools\adb.exe',
      'C:\platform-tools\adb.exe',
      "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe")) {
    if (Test-Path $candidate) { return (Resolve-Path $candidate).Path }
  }
  throw 'adb not found. Pass -Adb <path to adb.exe>.'
}

function Invoke-Adb {
  param([string[]]$Arguments)
  $output = & $script:adbPath @Arguments 2>&1
  if ($LASTEXITCODE -ne 0) {
    throw ("adb {0} failed ({1}): {2}" -f ($Arguments -join ' '), $LASTEXITCODE, ($output -join ' | '))
  }
  return $output
}

function Invoke-Su {
  param([string]$Command)
  return (Invoke-Adb @('-s', $Serial, 'shell', "su -c `"$Command`"") | ForEach-Object { "$_" })
}

# 1. connect
$script:adbPath = Find-Adb
Write-Host "[1/6] adb: $script:adbPath"
if (-not $DryRun) {
  & $script:adbPath connect $Serial | Out-Null
  $devices = (& $script:adbPath devices) -join "`n"
  if ($devices -notmatch [regex]::Escape($Serial)) {
    throw "N1 is not reachable as $Serial.`n  - tailscale status | Select-String n7500`n  - adb connect $Serial (needs MagicDNS, use the 100.x IP only as a fallback)"
  }
  if ($devices -match ([regex]::Escape($Serial) + '\s+offline')) {
    throw "$Serial is listed but offline. Retry: adb disconnect $Serial; adb connect $Serial. If it stays offline, use the tailnet IP after checking 'tailscale status'."
  }
  Write-Host "      device online: $Serial"
}

# 2. plan
$defaultFiles = @(
  'app.py', 'protocol.py', 'streaming.py', 'audio.py', 'morse.py',
  'signal_monitor.py', 'transcribe.py', 'tailscale_manager.py', 'requirements.txt',
  'static/index.html', 'static/local-webview.html', 'static/pcm-worklet.js',
  'static/natural-voice.js'
)
if (-not $Files -or $Files.Count -eq 0) { $Files = $defaultFiles }
$version = (Select-String -Path (Join-Path $serverDir 'app.py') -Pattern "SERVER_VERSION = '([^']+)'" |
  Select-Object -First 1).Matches[0].Groups[1].Value
if (-not $version) { throw 'SERVER_VERSION not found in server/app.py' }
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = "/data/n7500-server/backups/pre-$version-$stamp"
Write-Host "[2/6] tree version $version · $($Files.Count) files · backup $backup"

$localHash = @{}
foreach ($file in $Files) {
  $local = Join-Path $serverDir $file
  if (-not (Test-Path $local)) { throw "missing local file: $file" }
  $localHash[$file] = (Get-FileHash -Algorithm SHA256 $local).Hash.ToLower()
}

if ($DryRun) {
  Write-Host '[dry-run] no backup, no push, no restart.'
  return
}

# 3. backup
if ($SkipBackup) {
  Write-Host '[3/6] backup skipped (-SkipBackup)'
} else {
  $parts = New-Object System.Collections.Generic.List[string]
  $parts.Add("mkdir -p '$backup'")
  foreach ($dir in ($Files | ForEach-Object { Split-Path $_ -Parent } | Sort-Object -Unique | Where-Object { $_ })) {
    $parts.Add("mkdir -p '$backup/$dir'")
  }
  foreach ($file in $Files) { $parts.Add("cp -a '$remote/$file' '$backup/$file'") }
  Invoke-Su ($parts -join '; ') | Out-Null
  $count = ((Invoke-Su "find '$backup' -type f | wc -l") -join '').Trim()
  if ([int]$count -ne $Files.Count) { throw "backup incomplete: $count of $($Files.Count) files in $backup" }
  Write-Host "      backed up $count files"
}

# 4. push
$dirs = @($Files | ForEach-Object { Split-Path $_ -Parent } | Sort-Object -Unique | Where-Object { $_ })
$mkdir = ($dirs | ForEach-Object { "$staging/$_" }) -join ' '
Invoke-Adb @('-s', $Serial, 'shell', "rm -rf $staging; mkdir -p $staging $mkdir") | Out-Null
foreach ($file in $Files) {
  $local = (Join-Path $serverDir $file).Replace('\', '/')
  Invoke-Adb @('-s', $Serial, 'push', $local, "$staging/$file") | Out-Null
}
Write-Host "[4/6] pushed $($Files.Count) files"

# 5. install and restart
$parts = New-Object System.Collections.Generic.List[string]
foreach ($dir in $dirs) { $parts.Add("mkdir -p '$remote/$dir'") }
foreach ($file in $Files) { $parts.Add("cp '$staging/$file' '$remote/$file'") }
foreach ($file in $Files) { $parts.Add("chmod 644 '$remote/$file'") }
Invoke-Su ($parts -join '; ') | Out-Null

$hashes = @{}
$hashLines = Invoke-Su ("cd '$remote'; sha256sum " + (($Files | ForEach-Object { "'$_'" }) -join ' '))
foreach ($line in $hashLines) {
  if ("$line" -match '^([0-9a-f]{64})\s+\*?(.+)$') { $hashes[$Matches[2].Trim()] = $Matches[1] }
}
$bad = @()
foreach ($file in $Files) {
  if (-not $hashes.ContainsKey($file)) { $bad += "$file(no hash)"; continue }
  if ($hashes[$file] -ne $localHash[$file]) { $bad += $file }
}
if ($bad.Count) { throw ("installed files differ from the tree: " + ($bad -join ', ')) }
Write-Host '[5/6] installed · all SHA-256 match the tree'

if ($NoRestart) {
  Write-Host '      restart skipped (-NoRestart): the running process still serves the old code'
  return
}
Invoke-Su '/data/n7500-server/stop.sh; sleep 1; /data/n7500-server/start.sh' | ForEach-Object { Write-Host "      $_" }
Start-Sleep -Seconds 3

# 6. verify
$verifyPath = Join-Path $env:TEMP 'n7500-verify.py'
$verifyBody = @"
import json, urllib.request
BASE = 'http://127.0.0.1:8081'
def env(k):
    for line in open('/opt/n7500/.env', encoding='utf-8'):
        line = line.strip()
        if line.startswith(k + '='): return line.split('=', 1)[1]
    raise SystemExit('missing ' + k)
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
r = op.open(urllib.request.Request(BASE + '/login', data=json.dumps({'token': env('CONTROL_TOKEN')}).encode(),
    headers={'Content-Type': 'application/json', 'Origin': BASE}), timeout=10)
cookie = r.headers.get('Set-Cookie', '').split(';')[0]
d = json.loads(op.open(urllib.request.Request(BASE + '/api/system',
    headers={'Cookie': cookie, 'Origin': BASE}), timeout=10).read())
print('VERSION=' + d['server']['version'])
print('GATEWAY=' + str(d['gateway'].get('connected')) + '/' + str(d['gateway'].get('ready')))
print('PTT=' + str(d['radio'].get('ptt_active')))
print('TAILSCALE=' + str((d.get('tailscale') or {}).get('online')))
"@
[System.IO.File]::WriteAllText($verifyPath, $verifyBody.Replace("`r`n", "`n"), (New-Object System.Text.UTF8Encoding($false)))
Invoke-Adb @('-s', $Serial, 'push', $verifyPath.Replace('\', '/'), '/data/local/tmp/n7500-verify.py') | Out-Null
$lines = Invoke-Su 'cp /data/local/tmp/n7500-verify.py /data/n7500-server/rootfs/tmp/n7500-verify.py; chroot /data/n7500-server/rootfs /opt/n7500/venv/bin/python /tmp/n7500-verify.py; rm -f /data/n7500-server/rootfs/tmp/n7500-verify.py /data/local/tmp/n7500-verify.py'
$lines | Where-Object { $_ -like '*=*' } | ForEach-Object { Write-Host "      $_" }
$reported = (($lines | Where-Object { "$_" -like 'VERSION=*' }) -join '').Replace('VERSION=', '').Trim()
if ($reported -ne $version) {
  throw "N1 reports '$reported' but the tree is '$version'.`nRollback: su -c `"cp -a $backup/. $remote/; /data/n7500-server/stop.sh; sleep 1; /data/n7500-server/start.sh`""
}
Write-Host "[6/6] verified $version on N1"
Write-Host "      rollback: su -c `"cp -a $backup/. $remote/; /data/n7500-server/stop.sh; sleep 1; /data/n7500-server/start.sh`""
