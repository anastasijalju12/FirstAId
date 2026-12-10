<#
  Start FirstAId in Docker with one command:   .\start.ps1
  Runs the app with the real ML service (person 2's model and decision engine, contract 2.0).
    (first time: fetches and verifies the model, its dependencies and the ML code into ml\vendor, ~400 MB)
  Fallback without the ML service:  .\start.ps1 -MockML   (simulated planning, every result marked SIMULATED)
  - creates/extends .env with random secrets where they are missing (never printed),
  - builds and starts the containers (docker compose up -d --build),
  - waits until the app answers and opens it in the browser.
  Stop with:  docker compose down      (data is kept; `docker compose down -v` deletes it)
#>
# -WithML is accepted for older instructions: the ML service is now the default.
param([switch]$NoBrowser, [switch]$MockML, [switch]$WithML)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

docker info *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "Docker is not running. Start Docker Desktop, wait until it says 'Engine running', then run this again."; exit 1 }

$envFile = Join-Path $PSScriptRoot ".env"
if (-not (Test-Path $envFile)) { Copy-Item (Join-Path $PSScriptRoot ".env.example") $envFile }

function Get-EnvValue([string]$name, [string]$file) {
    if (-not (Test-Path $file)) { return $null }
    foreach ($line in [IO.File]::ReadAllLines($file)) {
        if ($line -match "^\s*$name\s*=(.*)$") { return $Matches[1].Trim() }
    }
    return $null
}
function New-Secret([int]$bytes = 32) {
    $b = New-Object byte[] $bytes
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    return -join ($b | ForEach-Object { $_.ToString("x2") })
}
function Set-EnvDefault([string]$name, [string]$value) {
    $current = Get-EnvValue $name $envFile
    if ([string]::IsNullOrEmpty($current)) {
        $lines = [Collections.Generic.List[string]]([IO.File]::ReadAllLines($envFile))
        $idx = -1
        for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i] -match "^\s*$name\s*=") { $idx = $i } }
        if ($idx -ge 0) { $lines[$idx] = "$name=$value" } else { $lines.Add("$name=$value") }
        [IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding($false)))
        return $true
    }
    return $false
}

# Secrets: generated once, kept in .env (git-ignored).
if (Set-EnvDefault "POSTGRES_PASSWORD" (New-Secret 24)) { Write-Host "Generated POSTGRES_PASSWORD in .env" }
if (Set-EnvDefault "JWT_SECRET" (New-Secret 48)) { Write-Host "Generated JWT_SECRET in .env" }
if ([string]::IsNullOrEmpty((Get-EnvValue "SEED_DEMO" $envFile))) { [void](Set-EnvDefault "SEED_DEMO" "true") }
# Demo passwords: reuse the ones of the local setup (backend/.env) if there are any, else random.
$backendEnv = Join-Path $PSScriptRoot "backend\.env"
foreach ($n in "SEED_DEMO_ADMIN_PASSWORD", "SEED_DEMO_LOCAL_PASSWORD") {
    $v = Get-EnvValue $n $backendEnv
    if ([string]::IsNullOrEmpty($v)) { $v = New-Secret 9 }
    if (Set-EnvDefault $n $v) { Write-Host "Set $n in .env" }
}

$composeFiles = @("-f", "docker-compose.yml")
if ($MockML) {
    $composeFiles += @("-f", "docker-compose.mock.yml")
    Write-Host "Starting WITHOUT the ML service: planning results are simulated (marked SIMULATED)."
} else {
    $vendor = Join-Path $PSScriptRoot "ml\vendor"
    $ready = (Test-Path "$vendor\wheels") -and (Test-Path "$vendor\model\chronos-bolt-tiny\REVISION") -and (Test-Path "$vendor\ml-src\PINNED_COMMIT")
    # Re-fetch the ML code when vendor.py pins another commit than the one fetched.
    $pinned = [regex]::Match((Get-Content (Join-Path $PSScriptRoot "ml\vendor.py") -Raw), 'ML_COMMIT = "([0-9a-f]+)"').Groups[1].Value
    if ($ready -and -not ((Get-Content "$vendor\ml-src\PINNED_COMMIT" -Raw) -match $pinned)) { $ready = $false }
    if (-not $ready) {
        Write-Host "Fetching the ML service inputs (pinned and verified) into ml\vendor ..."
        $vendorScript = Join-Path $PSScriptRoot "ml\vendor.py"
        if (Get-Command py -ErrorAction SilentlyContinue) { py -3 $vendorScript } else { python $vendorScript }
        if ($LASTEXITCODE -ne 0) { Write-Host "ml\vendor.py failed (see above). To start without the ML service: .\start.ps1 -MockML"; exit 1 }
    }
}
docker compose @composeFiles up -d --build
if ($LASTEXITCODE -ne 0) { Write-Host "docker compose failed (see above)."; exit 1 }

$port = Get-EnvValue "WEB_PORT" $envFile
if ([string]::IsNullOrEmpty($port)) { $port = "8080" }
$url = "http://localhost:$port"
Write-Host "Waiting for $url (the first start loads demo data and can take a few minutes)..."
$deadline = (Get-Date).AddMinutes(10)
do {
    Start-Sleep -Seconds 3
    $code = 0
    try { $code = (Invoke-WebRequest "$url/api/v1/auth/me" -UseBasicParsing -TimeoutSec 5).StatusCode }
    catch { if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode } }
} until ($code -eq 401 -or $code -eq 200 -or (Get-Date) -gt $deadline)
if ($code -ne 401 -and $code -ne 200) { Write-Host "Not ready yet. Check: docker compose logs backend"; exit 1 }

Write-Host "FirstAId is running at $url"
Write-Host "Demo sign-in: admin@firstaid.example (password: SEED_DEMO_ADMIN_PASSWORD in .env)"
if (-not $NoBrowser) { Start-Process $url }
