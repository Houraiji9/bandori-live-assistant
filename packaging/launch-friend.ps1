$ErrorActionPreference = 'Stop'
function Test-ReleaseVersion($Value) {
    # Keep equivalent to product_updates.validate_version.
    return ($Value -is [string] -and
        $Value -cmatch '\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\z' -and
        -not $Value.Contains('..') -and -not $Value.EndsWith('.') -and
        $Value -notmatch '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$')
}
try {
    $installRoot = $PSScriptRoot
    $pointer = Get-Content -LiteralPath (Join-Path $installRoot 'active-version.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $version = $pointer.version
    if (-not (Test-ReleaseVersion $version)) { throw 'Invalid active version.' }
    $versionRoot = [IO.Path]::GetFullPath((Join-Path (Join-Path $installRoot 'versions') $version))
    $entry = [string]$pointer.entrypoint
    if ([IO.Path]::IsPathRooted($entry)) { throw 'Entrypoint must be relative.' }
    $executable = [IO.Path]::GetFullPath((Join-Path $installRoot $entry))
    if (-not $executable.StartsWith($versionRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase) -or [IO.Path]::GetExtension($executable) -ne '.exe') { throw 'Entrypoint must be an executable inside the selected version.' }
    if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) { throw 'Active version executable is missing. Extract the complete package again.' }
    $env:BANDORI_INSTALL_ROOT = $installRoot
    $env:BANDORI_DATA_ROOT = Join-Path $installRoot '本地数据'
    Start-Process -FilePath $executable -WorkingDirectory $versionRoot
} catch {
    Write-Host ('启动失败: ' + $_.Exception.Message)
    Read-Host '按回车关闭'
    exit 1
}
