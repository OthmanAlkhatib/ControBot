param(
    [string]$Output = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $Output) {
    $DistDirectory = Join-Path $ProjectRoot "dist"
    New-Item -ItemType Directory -Force -Path $DistDirectory | Out-Null
    $Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $Output = Join-Path $DistDirectory "controbot-$Stamp.tar.gz"
}
$Output = [System.IO.Path]::GetFullPath($Output)

tar.exe --exclude="*/__pycache__" --exclude="*.pyc" -czf $Output -C $ProjectRoot `
    src migrations scripts deploy requirements.txt pyproject.toml README.md IMPLEMENTATION_STATUS.md
if ($LASTEXITCODE -ne 0) {
    throw "Failed to build release archive."
}

Write-Output "release=$Output"
