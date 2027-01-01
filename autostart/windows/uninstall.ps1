# Stops the hub and removes its shortcuts. Your saved data stays in Docker.
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
. (Join-Path $PSScriptRoot 'docker.ps1')
foreach ($folder in @([Environment]::GetFolderPath('Startup'), [Environment]::GetFolderPath('Desktop'))) {
    Remove-Item (Join-Path $folder 'Unified Hub.lnk') -ErrorAction SilentlyContinue
}
docker compose --project-directory $root down
Write-Host 'Removed. To erase the saved data too, run: docker volume rm unified-hub_hub-data'
