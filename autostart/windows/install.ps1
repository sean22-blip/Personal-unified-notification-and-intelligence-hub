# Builds and starts the hub, then makes it open when you sign in to Windows.
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
. (Join-Path $PSScriptRoot 'docker.ps1')

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host 'Docker Desktop is not installed. Get it from https://www.docker.com/products/docker-desktop/ and run this again.' -ForegroundColor Yellow
    exit 1
}

$envFile = Join-Path $root '.env'
if (-not (Test-Path $envFile)) { Copy-Item (Join-Path $root '.env.example') $envFile }

if (-not (Test-Docker)) {
    Write-Host 'Starting Docker Desktop. This can take a few minutes.'
    if ($DockerDesktop) { Start-Process $DockerDesktop }
    $limit = (Get-Date).AddMinutes(6)
    while (-not (Test-Docker) -and (Get-Date) -lt $limit) { Start-Sleep -Seconds 3 }
    if (-not (Test-Docker)) {
        Write-Host 'Docker did not start. Open Docker Desktop, wait until it says it is running, then run this again.' -ForegroundColor Yellow
        exit 1
    }
}

Write-Host 'Building and starting the hub.'
docker compose --project-directory $root up -d --build
if ($LASTEXITCODE -ne 0) {
    Write-Host 'The hub did not start. The lines above say why.' -ForegroundColor Red
    exit 1
}

$shell = New-Object -ComObject WScript.Shell
$open = Join-Path $PSScriptRoot 'open-hub.ps1'
foreach ($folder in @([Environment]::GetFolderPath('Startup'), [Environment]::GetFolderPath('Desktop'))) {
    $link = $shell.CreateShortcut((Join-Path $folder 'Unified Hub.lnk'))
    $link.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $link.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$open`""
    $link.WorkingDirectory = $root
    $link.WindowStyle = 7
    $link.Description = 'Open the Unified Hub dashboard'
    $link.Save()
}

Write-Host 'Done. The dashboard opens now, and each time you sign in to Windows.' -ForegroundColor Green
& $open -NoStudy
