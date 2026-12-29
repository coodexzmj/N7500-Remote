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
  # adb writes progress to stderr, so stderr must not abort the run here.
  param([string[]]$Arguments)
  $previous = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $output = & $script:adbPath @Arguments 2>&1
    $code = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $previous
  }
  if ($code -ne 0) {
    throw ("adb {0} failed ({1}): {2}" -f ($Arguments -join ' '), $code, ($output -join ' | '))
  }
  return @($output | Where-Object { "$_" -notmatch '^\S+\s*\d+ file[s]? pushed' })
}

function Invoke-Root {
  # Runs a shell script as root on N1. The script travels as a file, so no
  # nested quoting has to survive the local shell -> adb -> device shell chain.
  param([string]$Script)
  $path = Join-Path $env:TEMP 'n7500-step.sh'
  $body = "set -e`n" + $Script.Replace("`r`n", "`n") + "`n"
  [System.IO.File]::WriteAllText($path, $body, (New-Object System.Text.UTF8Encoding($false)))
  Invoke-Adb @('-s', $Serial, 'push', $path.Replace('\', '/'), '/data/local/tmp/n7500-step.sh') | Out-Null
  return (Invoke-Adb @('-s', $Serial, 'shell', 'su 0 sh /data/local/tmp/n7500-step.sh') | ForEach-Object { "$_" })
}

# 1. connect
$script:adbPath = Find-Adb
Write-Host "[1/6] adb: $script:adbPath"
if (-not $DryRun) {
  & $script:adbPath connect $Serial | Out-Null
  $devices = (& $script:adbPath devices) -join "`n"
  if ($devices -notmatch [regex]::Escape($Serial)) {
    throw "N1 is not reachable as $Serial.`n  - tailscale status | Select-String n7500`n  - adb connect $Serial (MagicDNS name preferred, 100.x IP as fallback)"
  }
  if ($devices -match ([regex]::Escape($Serial) + '\s+offline')) {
    throw "$Serial is listed but offline. Try: adb disconnect $Serial; adb connect $Serial. If it stays offline check the tailnet address with 'tailscale status'."
  }
  Write-Host "      device online: $Serial"
}

# 2. plan
$defaultFiles = @(
  'app.py', 'auth.py', 'audit.py', 'protocol.py', 'streaming.py', 'audio.py', 'morse.py',
  'signal_monitor.py', 'tnc.py', 'transcribe.py', 'tailscale_manager.py', 'htcloud.py', 'requirements.txt',
  'proto/im.proto', 'proto/im.proto.bin', 'proto/um.proto', 'proto/um.proto.bin',
  'static/index.html', 'static/local-webview.html', 'static/pcm-worklet.js',
  'static/natural-voice.js', 'static/demo-mock.js', 'static/simulator.html', 'static/leaflet.js', 'static/leaflet.css',
  'static/keytest.html'
)
if (-not $Files -or $Files.Count -eq 0) { $Files = $defaultFiles }
$version = (Select-String -Path (Join-Path $serverDir 'app.py') -Pattern "SERVER_VERSION = '([^']+)'" |
  Select-Object -First 1).Matches[0].Groups[1].Value
if (-not $version) { throw 'SERVER_VERSION not found in server/app.py' }
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = "/data/n7500-server/backups/pre-$version-$stamp"
Write-Host "[2/6] tree version $version | $($Files.Count) files | backup $backup"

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
  $lines = New-Object System.Collections.Generic.List[string]
  $lines.Add("mkdir -p '$backup'")
  foreach ($dir in ($Files | ForEach-Object { Split-Path $_ -Parent } | Sort-Object -Unique | Where-Object { $_ })) {
    $lines.Add("mkdir -p '$backup/$dir'")
  }
  # New files have nothing to back up yet; only existing ones are copied.
  foreach ($file in $Files) { $lines.Add("if [ -f '$remote/$file' ]; then cp -a '$remote/$file' '$backup/$file'; fi") }
  Invoke-Root ($lines -join "`n") | Out-Null
  $existingScript = "cd '$remote'`n" +
    (($Files | ForEach-Object { "if [ -f '$_' ]; then echo \$_; fi" }) -join "`n")
  $existingOutput = Invoke-Root $existingScript
  $existing = ($existingOutput | Where-Object { $_.Trim() -ne '' } | Measure-Object).Count
  $count = ((Invoke-Root "find '$backup' -type f | wc -l") -join '').Trim()
  if ([int]$count -ne [int]$existing) { throw "backup incomplete: $count of $existing existing files in $backup" }
  Write-Host "      backed up $count files (new files skipped: $($Files.Count - $existing))"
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
$lines = New-Object System.Collections.Generic.List[string]
foreach ($dir in $dirs) { $lines.Add("mkdir -p '$remote/$dir'") }
foreach ($file in $Files) { $lines.Add("cp '$staging/$file' '$remote/$file'") }
foreach ($file in $Files) { $lines.Add("chmod 644 '$remote/$file'") }
Invoke-Root ($lines -join "`n") | Out-Null

$hashes = @{}
$hashLines = Invoke-Root ("cd '$remote'`nsha256sum " + (($Files | ForEach-Object { "'$_'" }) -join ' '))
foreach ($line in $hashLines) {
  if ("$line" -match '^([0-9a-f]{64})\s+\*?(.+)$') { $hashes[$Matches[2].Trim()] = $Matches[1] }
}
$bad = @()
foreach ($file in $Files) {
  if (-not $hashes.ContainsKey($file)) { $bad += "$file(no hash)"; continue }
  if ($hashes[$file] -ne $localHash[$file]) { $bad += $file }
}
if ($bad.Count) { throw ("installed files differ from the tree: " + ($bad -join ', ')) }
Write-Host '[5/6] installed | all SHA-256 match the tree'

if ($NoRestart) {
  Write-Host '      restart skipped (-NoRestart): the running process still serves the old code'
  return
}
Invoke-Root '/data/n7500-server/stop.sh
sleep 1
/data/n7500-server/start.sh' | ForEach-Object { Write-Host "      $_" }
Start-Sleep -Seconds 3

# 6. verify
$verifyPath = Join-Path $env:TEMP 'n7500-verify.py'
$verifyBody = @"
import json, time, urllib.request
BASE = 'http://127.0.0.1:8081'
def env(k):
    for line in open('/opt/n7500/.env', encoding='utf-8'):
        line = line.strip()
        if line.startswith(k + '='): return line.split('=', 1)[1]
    raise SystemExit('missing ' + k)
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
def req(path, data=None):
    return urllib.request.Request(BASE + path, data=data,
        headers={'Content-Type': 'application/json', 'Origin': BASE})
# Log in exactly once; gateway reconnect wait happens inside this loop.
# The old PowerShell-level retry re-logged-in per attempt (no cookie) and left
# zombie owner sessions that filled the 5-session limit (n14 fix).
op.open(req('/login', json.dumps({'token': env('CONTROL_TOKEN')}).encode()), timeout=10)
state = {}
for attempt in range(6):
    d = json.loads(op.open(req('/api/system'), timeout=10).read())
    state = {
        'VERSION': d['server']['version'],
        'GATEWAY': str(d['gateway'].get('connected')) + '/' + str(d['gateway'].get('ready')),
        'PTT': str(d['radio'].get('ptt_active')),
        'TAILSCALE': str((d.get('tailscale') or {}).get('online')),
    }
    if state['GATEWAY'] == 'True/True': break
    time.sleep(5)
for key in ('VERSION', 'GATEWAY', 'PTT', 'TAILSCALE'):
    if key in state: print(key + '=' + state[key])
# Log out when done: the verify session must not occupy a concurrent-login slot.
try:
    op.open(urllib.request.Request(BASE + '/logout', data=b'', headers={'Origin': BASE}, method='POST'), timeout=10).read()
except Exception:
    pass
"@
[System.IO.File]::WriteAllText($verifyPath, $verifyBody.Replace("`r`n", "`n"), (New-Object System.Text.UTF8Encoding($false)))
Invoke-Adb @('-s', $Serial, 'push', $verifyPath.Replace('\', '/'), '/data/local/tmp/n7500-verify.py') | Out-Null
$lines = Invoke-Root "cp /data/local/tmp/n7500-verify.py /data/n7500-server/rootfs/tmp/n7500-verify.py
chroot /data/n7500-server/rootfs /opt/n7500/venv/bin/python /tmp/n7500-verify.py
rm -f /data/n7500-server/rootfs/tmp/n7500-verify.py" | Where-Object { "$_" -like '*=*' }
$state = @{}
foreach ($line in $lines) {
  if ("$line" -match '^([A-Z_]+)=(.*)$') { $state[$Matches[1]] = $Matches[2] }
}
Invoke-Root 'rm -f /data/local/tmp/n7500-verify.py' | Out-Null
foreach ($key in 'VERSION', 'GATEWAY', 'PTT', 'TAILSCALE') {
  if ($state.ContainsKey($key)) { Write-Host ("      {0}={1}" -f $key, $state[$key]) }
}
if ($state['GATEWAY'] -ne 'True/True') { Write-Host '      warning: gateway not connected yet; check the APK service if this persists' }
$reported = "$($state['VERSION'])".Trim()
if ($reported -ne $version) {
  throw "N1 reports '$reported' but the tree is '$version'.`nRollback: copy $backup/. back to $remote and run /data/n7500-server/stop.sh then start.sh"
}
Write-Host "[6/6] verified $version on N1"
Write-Host "      rollback: cp -a $backup/. $remote/ ; /data/n7500-server/stop.sh ; sleep 1 ; /data/n7500-server/start.sh"
