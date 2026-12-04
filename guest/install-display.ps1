#Requires -RunAsAdministrator
param(
    [Parameter(Mandatory)][string]$DriverRoot,
    [string]$ResizeHelper
)
$ErrorActionPreference = 'Stop'
# DriverRoot directly contains NetKVM, viogpudo and vioserial.
$display = Join-Path $DriverRoot 'viogpudo\w11\ARM64'
if (!$ResizeHelper) { $ResizeHelper = Join-Path $display 'viogpuap.exe' }
$serviceFile = Join-Path $display 'vgpusrv.exe'
$files = @($serviceFile, $ResizeHelper)
$infs = @('NetKVM\w11\ARM64\netkvm.inf','viogpudo\w11\ARM64\viogpudo.inf','vioserial\w11\ARM64\vioser.inf')
foreach ($inf in $infs) { $files += Join-Path $DriverRoot $inf }
foreach ($file in $files) { if (!(Test-Path -LiteralPath $file -PathType Leaf)) {throw "Missing $file"} }
foreach ($inf in $infs) {
    pnputil.exe /add-driver (Join-Path $DriverRoot $inf) /install
    if ($LASTEXITCODE -notin 0,3010) {throw "Driver installation failed for $inf ($LASTEXITCODE)"}
}
$dest = Join-Path $env:ProgramFiles 'VirtIO Display Resize'
$bin = '"' + (Join-Path $dest 'vgpusrv.exe') + '"'
$svc = Get-CimInstance Win32_Service -Filter "Name='vgpusrv'"
if ($svc -and $svc.PathName.Trim('"') -ine $bin.Trim('"')) {
    throw "Existing resize service uses $($svc.PathName). Inspect its installed helper before updating."
}
New-Item -Force -ItemType Directory -Path $dest | Out-Null
if ($svc) { Stop-Service vgpusrv -ErrorAction Stop }
Copy-Item -LiteralPath $serviceFile -Destination (Join-Path $dest 'vgpusrv.exe') -Force
Copy-Item -LiteralPath $ResizeHelper -Destination (Join-Path $dest 'viogpuap.exe') -Force
if (!$svc) { New-Service -Name vgpusrv -BinaryPathName $bin -StartupType Automatic | Out-Null }
Set-Service vgpusrv -StartupType Automatic
Start-Service vgpusrv
Get-Service vgpusrv
