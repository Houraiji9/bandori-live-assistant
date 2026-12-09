param([string]$OutputDirectory = 'dist', [switch]$Public, [switch]$PersonalSettlement)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$distributionRoot = [System.IO.Path]::GetFullPath((Join-Path $projectRoot $OutputDirectory))
if (-not $distributionRoot.StartsWith($projectRoot + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) { throw 'Output directory must stay inside this project.' }
if (($Public -or $PersonalSettlement) -and (Test-Path -LiteralPath $distributionRoot)) { throw 'Select a new output directory for this build.' }
$python = Join-Path $projectRoot '.build-venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Create .build-venv with Python 3.9 x64 and install packaging/build-requirements.lock.txt first.' }
Push-Location -LiteralPath $projectRoot
$tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
$work = Join-Path $tempRoot ('bandori-build-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work -ErrorAction Stop | Out-Null
try {
    & $python -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'Dependency check failed.' }
    & $python (Join-Path $PSScriptRoot 'prepare-calibration.py')
    if ($LASTEXITCODE -ne 0) { throw 'Calibration preparation failed.' }
    if ($Public) {
        & $python (Join-Path $PSScriptRoot 'prepare-public-data.py')
        if ($LASTEXITCODE -ne 0) { throw 'Public data preparation failed.' }
        $env:BANDORI_PUBLIC_BUILD = '1'
    }
    & $python (Join-Path $PSScriptRoot 'build-frozen.py') $distributionRoot $work (Join-Path $PSScriptRoot 'portable.spec')
    if ($LASTEXITCODE -ne 0) { throw ('PyInstaller exited with code {0} (0x{0:X8}).' -f $LASTEXITCODE) }
    if ($PersonalSettlement) {
        $moduleRoot = Join-Path $PSScriptRoot 'generated\personal-modes'
        if (-not (Test-Path -LiteralPath (Join-Path $moduleRoot 'mode_worker.py'))) { throw 'Prepare the personal mode runtime first.' }
        if (-not (Test-Path -LiteralPath (Join-Path $moduleRoot 'provenance.json'))) { throw 'Prepare the original settlement runtime first.' }
        $target = Join-Path $distributionRoot '邦多利自用版\_internal\vendor\original-settlement'
        Copy-Item -LiteralPath $moduleRoot -Destination $target -Recurse
    }
    & $python (Join-Path $PSScriptRoot 'finalize-portable.py') (Join-Path $distributionRoot '邦多利自用版')
    if ($LASTEXITCODE -ne 0) { throw 'Portable inventory failed.' }
    $entry = Join-Path $distributionRoot '邦多利自用版\邦多利自用版.exe'
    & $python (Join-Path $projectRoot 'verification\verify-frozen-sources.py') $entry --check-only
    if ($LASTEXITCODE -ne 0) { throw 'Bundled modules do not match the project sources.' }
} finally {
    if ($Public) { Remove-Item Env:BANDORI_PUBLIC_BUILD -ErrorAction SilentlyContinue }
    Pop-Location
    $resolvedWork = (Resolve-Path -LiteralPath $work).ProviderPath
    if ([IO.Path]::GetDirectoryName($resolvedWork) -eq $tempRoot -and
        [IO.Path]::GetFileName($resolvedWork) -match '^bandori-build-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $resolvedWork -Recurse -Force
    }
}
