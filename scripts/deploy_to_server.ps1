<#
.SYNOPSIS
    Deploy GUSTONN AI (tunglab) CPU-only automation stack from Windows to a Linux VPS via SCP/SSH.
.EXAMPLE
    .\scripts\deploy_to_server.ps1 -Server "root@203.0.113.10" -RemoteDir "/opt/tunglab"
#>
param(
    [Parameter(Mandatory = $false)]
    [string]$Server = "",

    [Parameter(Mandatory = $false)]
    [string]$RemoteDir = "/opt/tunglab",

    [Parameter(Mandatory = $false)]
    [int]$SshPort = 22
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($Server)) {
    $Server = Read-Host "Enter target Linux server (user@host)"
}
if ([string]::IsNullOrWhiteSpace($Server)) {
    throw "Server (user@host) is required."
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = (Resolve-Path (Join-Path $ScriptDir "..")).Path

Write-Host "[1/5] Normalizing LF line endings for .sh and .sql files..." -ForegroundColor Cyan
$TargetFiles = Get-ChildItem -Path $ProjectDir -Recurse -File | Where-Object {
    $_.Extension -in @(".sh", ".sql")
}
foreach ($f in $TargetFiles) {
    $raw = [System.IO.File]::ReadAllText($f.FullName)
    $normalized = $raw.Replace("`r`n", "`n").Replace("`r", "`n")
    [System.IO.File]::WriteAllText($f.FullName, $normalized, (New-Object System.Text.UTF8Encoding($false)))
}

Write-Host "[2/5] Preparing remote directory $RemoteDir on $Server..." -ForegroundColor Cyan
& ssh -p $SshPort $Server "mkdir -p '$RemoteDir'"
if ($LASTEXITCODE -ne 0) { throw "SSH mkdir failed." }

Write-Host "[3/5] Copying tunglab stack to ${Server}:${RemoteDir} via SCP..." -ForegroundColor Cyan
$ItemsToCopy = @(
    "docker-compose.yml",
    ".env.example",
    "init_db.sql",
    "README.md",
    "media_worker",
    "n8n_workflows",
    "scripts",
    "tests"
)
$FullPaths = @()
foreach ($item in $ItemsToCopy) {
    $p = Join-Path $ProjectDir $item
    if (Test-Path $p) {
        $FullPaths += $p
    }
}
& scp -P $SshPort -r @FullPaths "${Server}:${RemoteDir}/"
if ($LASTEXITCODE -ne 0) { throw "SCP transfer failed." }

Write-Host "[4/5] Checking RAM/Swap (create 4GB swap if RAM <= 8GB) & starting Docker stack..." -ForegroundColor Cyan
$RemoteScript = @'
set -euo pipefail
cd "__REMOTE_DIR__"
TOTAL_MEM_MB=$(awk '/MemTotal/ {printf "%d", $2/1024}' /proc/meminfo)
SWAP_MB=$(awk '/SwapTotal/ {printf "%d", $2/1024}' /proc/meminfo)
echo "[REMOTE] Detected RAM: ${TOTAL_MEM_MB} MB | Swap: ${SWAP_MB} MB"
if [ "${TOTAL_MEM_MB}" -le 8500 ] && [ "${SWAP_MB}" -lt 2048 ]; then
  if [ ! -f /swapfile ]; then
    echo "[REMOTE] RAM <= 8GB and Swap < 2GB. Creating 4GB /swapfile..."
    sudo fallocate -l 4G /swapfile || sudo dd if=/dev/zero of=/swapfile bs=1M count=4096
    sudo chmod 600 /swapfile
    sudo mkswap /swapfile
    sudo swapon /swapfile
    if ! grep -q '/swapfile' /etc/fstab; then
      echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
    fi
  fi
fi
if [ ! -f .env ]; then
  cp .env.example .env
  echo "[REMOTE] Created .env from .env.example (update secrets before production)."
fi
chmod +x scripts/*.sh
mkdir -p data/media/output data/media/music data/media/tmp
docker compose up -d --build
'@
$RemoteScript = $RemoteScript.Replace("__REMOTE_DIR__", $RemoteDir).Replace("`r`n", "`n")
$RemoteScript | & ssh -p $SshPort $Server "bash -s"
if ($LASTEXITCODE -ne 0) { throw "Remote deployment failed." }

Write-Host "[5/5] Verifying media-worker /health endpoint..." -ForegroundColor Cyan
& ssh -p $SshPort $Server "sleep 5 && curl -fsS http://127.0.0.1:8000/health && echo ''"
if ($LASTEXITCODE -ne 0) { throw "Health check failed on remote server." }

Write-Host "[DONE] GUSTONN AI stack deployed successfully to ${Server}:${RemoteDir}" -ForegroundColor Green
