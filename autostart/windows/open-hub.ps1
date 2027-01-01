# Starts Docker if needed, waits for the hub, then opens it in its own window.
param([switch]$NoStudy)
$ErrorActionPreference = 'SilentlyContinue'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$set = @{ HUB_PORT = '8000'; BONSAI_MODEL = '4B'; STUDY_AUTO_OPEN = '1'; HUB_BROWSER = '' }
foreach ($line in Get-Content (Join-Path $root '.env')) {
    if ($line -match '^\s*(HUB_PORT|BONSAI_DIR|BONSAI_MODEL|STUDY_AUTO_OPEN|HUB_BROWSER)\s*=\s*(.+?)\s*$') { $set[$Matches[1]] = $Matches[2].Trim('"') }
}
$url = "http://localhost:$($set.HUB_PORT)"
. (Join-Path $PSScriptRoot 'docker.ps1')

function Test-Hub {
    try { return (Invoke-WebRequest "$url/healthz" -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 } catch { return $false }
}

# Start Bonsai 2 in a small window, unless it is already answering.
$server = if ($set.BONSAI_DIR) { Join-Path $set.BONSAI_DIR 'scripts\start_llama_server.ps1' }
if ($server -and (Test-Path $server)) {
    $running = try { (Invoke-WebRequest 'http://127.0.0.1:8080/health' -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 } catch { $false }
    if (-not $running) {
        $env:BONSAI_MODEL = $set.BONSAI_MODEL
        # Its messages go to bonsai.log, so a failed start can be explained.
        $log = Join-Path $root 'bonsai.log'
        $run = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$server`" -np 1 > `"$log`" 2>&1"
        Start-Process cmd.exe -WindowStyle Minimized -WorkingDirectory $set.BONSAI_DIR -ArgumentList "/d /s /c `"title Bonsai 2 & $run`""
    }
}

if (-not (Test-Hub)) {
    if (-not (Test-Docker) -and $DockerDesktop) { Start-Process $DockerDesktop }
    $asked = $false
    $limit = (Get-Date).AddMinutes(6)
    while (-not (Test-Hub) -and (Get-Date) -lt $limit) {
        Start-Sleep -Seconds 3
        if (-not $asked) {
            if (Test-Docker) {
                # Also covers a container that was stopped by hand.
                docker compose --project-directory $root up -d *> $null
                $asked = $true
            }
        }
    }
}

$known = [ordered]@{
    edge   = 'Microsoft\Edge\Application\msedge.exe'
    brave  = 'BraveSoftware\Brave-Browser\Application\brave.exe'
    chrome = 'Google\Chrome\Application\chrome.exe'
}
$wanted = if ($known.Contains($set.HUB_BROWSER)) { @($set.HUB_BROWSER) + $known.Keys } else { $known.Keys }
$browser = foreach ($name in $wanted) {
    foreach ($base in $env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA) {
        if ($base -and (Test-Path "$base\$($known[$name])")) { "$base\$($known[$name])" }
    }
}
$browser = $browser | Select-Object -First 1
function Open-Page($address) {
    if ($browser) { Start-Process $browser -ArgumentList "--app=$address", '--start-maximized' } else { Start-Process $address }
}
Open-Page $url

# Then the Study page, every time. STUDY_AUTO_OPEN=0 turns this off.
if ($set.STUDY_AUTO_OPEN -ne '0' -and -not $NoStudy) {
    Start-Sleep -Seconds 2
    Open-Page "$url/#study"
}
