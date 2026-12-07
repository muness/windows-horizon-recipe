#Requires -RunAsAdministrator
param(
    [Parameter(Mandatory)][string]$DriverRoot,
    [string]$ResizeHelper,
    [ValidatePattern('^[0-9a-fA-F]{64}$')][string]$ResizeHelperSHA256,
    [switch]$HelperOnly
)
$ErrorActionPreference = 'Stop'
# DriverRoot directly contains NetKVM, viogpudo and vioserial.
$display = Join-Path $DriverRoot 'viogpudo\w11\ARM64'
$stock = Join-Path $display 'viogpuap.exe'
if ($HelperOnly -and !$ResizeHelper) { throw 'HelperOnly requires the replacement helper' }
if ($ResizeHelper -and !$ResizeHelperSHA256) { throw 'Pass ResizeHelperSHA256 from the trusted build host' }
if (!$ResizeHelper) { $ResizeHelper = $stock }
$serviceFile = Join-Path $display 'vgpusrv.exe'
$files = @($serviceFile, $stock, $ResizeHelper)
$infs = if (!$HelperOnly) { 'NetKVM\w11\ARM64\netkvm.inf','viogpudo\w11\ARM64\viogpudo.inf','vioserial\w11\ARM64\vioser.inf' }
foreach ($inf in $infs) { $files += Join-Path $DriverRoot $inf }
foreach ($file in $files) { if (!(Test-Path -LiteralPath $file -PathType Leaf)) {throw "Missing $file"} }
$desiredHash = (Get-FileHash -LiteralPath $ResizeHelper).Hash
if ($ResizeHelperSHA256 -and $desiredHash -ne $ResizeHelperSHA256) { throw 'Replacement helper hash mismatch' }
$stockHash = (Get-FileHash -LiteralPath $stock).Hash
$dest = Join-Path $env:ProgramFiles 'VirtIO Display Resize'
$bin = '"' + (Join-Path $dest 'vgpusrv.exe') + '"'
$svc = Get-CimInstance Win32_Service -Filter "Name='vgpusrv'"
if ($svc -and $svc.PathName.Trim('"') -ine $bin.Trim('"')) {
    throw "Existing resize service uses $($svc.PathName). Inspect its installed helper before updating."
}
$helper = Join-Path $dest 'viogpuap.exe'
$backup = $helper + '.stock'
if ($HelperOnly -and (!$svc -or !(Test-Path -LiteralPath $helper) -or
    (Get-FileHash -LiteralPath (Join-Path $dest 'vgpusrv.exe')).Hash -ne (Get-FileHash -LiteralPath $serviceFile).Hash)) {
    throw 'Helper-only repair requires the installed service from this driver package'
}
if (Test-Path -LiteralPath $helper) {
    $installed = (Get-FileHash -LiteralPath $helper).Hash
    if ($installed -notin $stockHash,$desiredHash) { throw 'Refusing to overwrite a different installed helper' }
}
if ((Test-Path -LiteralPath $backup) -and (Get-FileHash -LiteralPath $backup).Hash -ne $stockHash) {
    throw 'Existing stock backup does not match the driver media'
}
foreach ($inf in $infs) {
    pnputil.exe /add-driver (Join-Path $DriverRoot $inf) /install
    if ($LASTEXITCODE -notin 0,3010) {throw "Driver installation failed for $inf ($LASTEXITCODE)"}
}
New-Item -Force -ItemType Directory -Path $dest | Out-Null
if ($desiredHash -ne $stockHash -and !(Test-Path -LiteralPath $backup)) {
    Copy-Item -LiteralPath $stock -Destination $backup
    if ((Get-FileHash -LiteralPath $backup).Hash -ne $stockHash) { throw 'Stock backup verification failed' }
}
$children = @(Get-Process viogpuap -ErrorAction SilentlyContinue | Where-Object Path -eq $helper)
if ($HelperOnly -and $installed -eq $desiredHash -and $svc.State -eq 'Running' -and $children.Count) {
    Set-Service vgpusrv -StartupType Automatic
    Get-Service vgpusrv
    return
}
if ($svc) { Stop-Service vgpusrv }
try {
    foreach ($child in $children) {
        if (!$child.WaitForExit(10000)) { throw 'The prior helper did not exit; not replacing it' }
    }
    if (!$HelperOnly) { Copy-Item -LiteralPath $serviceFile -Destination (Join-Path $dest 'vgpusrv.exe') -Force }
    Copy-Item -LiteralPath $ResizeHelper -Destination $helper -Force
    if ((Get-FileHash -LiteralPath $helper).Hash -ne $desiredHash) { throw 'Installed helper hash mismatch' }
    if (!$svc) { New-Service -Name vgpusrv -BinaryPathName $bin -StartupType Automatic | Out-Null }
    Set-Service vgpusrv -StartupType Automatic
    Start-Service vgpusrv
    if ($HelperOnly) {
        $deadline = [DateTime]::UtcNow.AddSeconds(10)
        while (!(Get-Process viogpuap -ErrorAction SilentlyContinue | Where-Object Path -eq $helper)) {
            if ([DateTime]::UtcNow -ge $deadline) { throw 'Helper did not launch in the interactive Windows session' }
            Start-Sleep -Milliseconds 250
        }
    }
} catch {
    if ($HelperOnly) {
        Stop-Service vgpusrv
        if (!(Test-Path -LiteralPath $helper) -or (Get-FileHash -LiteralPath $helper).Hash -ne $stockHash) {
            Copy-Item -LiteralPath $stock -Destination $helper -Force
        }
        Start-Service vgpusrv
    }
    throw
}
Get-Service vgpusrv
