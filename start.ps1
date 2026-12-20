$ErrorActionPreference = 'Stop'

$root = $PSScriptRoot
$versionsPath = Join-Path $root 'versions.json'
if (-not (Test-Path $versionsPath)) {
    throw "Missing versions.json at $versionsPath"
}
$versions = Get-Content -Raw -Path $versionsPath | ConvertFrom-Json

# Keep all uv, tool, and Hugging Face caches inside this folder.
$cacheRoot = Join-Path $root '.cache'
$tmpDir = Join-Path $cacheRoot 'tmp'
$env:UV_CACHE_DIR = Join-Path $cacheRoot 'uv'
$env:UV_TOOL_DIR = Join-Path $cacheRoot 'tools'
$env:UV_TOOL_BIN_DIR = Join-Path $cacheRoot 'tools-bin'
$env:HF_HOME = Join-Path $cacheRoot 'huggingface'

$uvDir = Join-Path $root '.tools\uv'
$uvExe = Join-Path $uvDir 'uv.exe'
$pythonDir = Join-Path $root '.tools\python'
$pythonExe = Join-Path $pythonDir 'python.exe'
$env:LOCAL_AI_UV = $uvExe
$env:LOCAL_AI_PYTHON = $pythonExe
$env:UV_PYTHON = $pythonExe
$env:UV_PYTHON_PREFERENCE = 'only-system'
$env:UV_MANAGED_PYTHON = '0'

function Download-Archive([string]$Url, [string]$OutFile) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $OutFile) | Out-Null
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curl) {
        & $curl.Source -fSL --progress-bar -o $OutFile $Url
        if ($LASTEXITCODE -ne 0) {
            throw "curl.exe failed ($LASTEXITCODE) downloading $Url"
        }
        return
    }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $prevProgress = $ProgressPreference
    $ProgressPreference = 'SilentlyContinue'
    try {
        Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing
    } finally {
        $ProgressPreference = $prevProgress
    }
}

if (-not (Test-Path $uvExe)) {
    Write-Host '[bootstrap] Downloading portable uv.exe...'
    $zipPath = Join-Path $tmpDir 'uv.zip'
    $extractDir = Join-Path $tmpDir 'uv-extract'
    New-Item -ItemType Directory -Force -Path $tmpDir, $uvDir | Out-Null
    if (Test-Path $extractDir) { Remove-Item -Recurse -Force $extractDir }

    Download-Archive $versions.uv_release_url $zipPath
    Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force

    $foundUv = Get-ChildItem -Path $extractDir -Filter 'uv.exe' -Recurse | Select-Object -First 1
    if (-not $foundUv) { throw 'uv.exe was not found inside the downloaded archive.' }
    Copy-Item -Path $foundUv.FullName -Destination $uvExe -Force

    $foundUvx = Get-ChildItem -Path $extractDir -Filter 'uvx.exe' -Recurse | Select-Object -First 1
    if ($foundUvx) { Copy-Item -Path $foundUvx.FullName -Destination (Join-Path $uvDir 'uvx.exe') -Force }

    Remove-Item -Recurse -Force $zipPath, $extractDir -ErrorAction SilentlyContinue
    Write-Host "[bootstrap] Installed portable uv at $uvExe"
}

if (-not (Test-Path $pythonExe)) {
    # Use the official PSF-signed NuGet package so Windows Smart App Control allows _ssl.pyd.
    Write-Host "[bootstrap] Downloading PSF-signed portable Python $($versions.python_version)..."
    $zipPath = Join-Path $tmpDir "python-$($versions.python_version).zip"
    $extractDir = Join-Path $tmpDir 'python-extract'
    New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null
    if (Test-Path $extractDir) { Remove-Item -Recurse -Force $extractDir }

    Download-Archive $versions.python_nuget_url $zipPath
    Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force

    $toolsDir = Join-Path $extractDir 'tools'
    if (-not (Test-Path (Join-Path $toolsDir 'python.exe'))) {
        throw 'tools\python.exe was not found inside the downloaded Python archive.'
    }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $pythonDir) | Out-Null
    if (Test-Path $pythonDir) { Remove-Item -Recurse -Force $pythonDir }
    Move-Item -Path $toolsDir -Destination $pythonDir

    Remove-Item -Recurse -Force $zipPath, $extractDir -ErrorAction SilentlyContinue
    Write-Host "[bootstrap] Installed portable Python at $pythonExe"
}

$runPy = Join-Path $root 'run.py'
& $pythonExe -u $runPy @args
exit $LASTEXITCODE
