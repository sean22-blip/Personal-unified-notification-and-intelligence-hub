# Finds Docker Desktop, whether it was installed for everyone or only for this user.
$DockerDesktop = @(
    "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe",
    "$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe",
    "$env:LOCALAPPDATA\Programs\Docker\Docker\Docker Desktop.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1

# The docker command may be missing from PATH until the next sign-in.
if (-not (Get-Command docker -ErrorAction SilentlyContinue) -and $DockerDesktop) {
    $bin = Join-Path (Split-Path $DockerDesktop) 'resources\bin'
    if (Test-Path $bin) { $env:Path = "$env:Path;$bin" }
}

function Test-Docker {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { return $false }
    docker info *> $null
    return $LASTEXITCODE -eq 0
}
