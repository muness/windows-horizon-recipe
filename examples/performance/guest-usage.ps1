# CPU by process name inside the guest over a period, in percent of one core. Read-only.
# Run through guest-ps (see vm-usage beside this file): guest-usage.ps1 [-Seconds 120] [-Step 10] [-Top 8]
param([int]$Seconds = 120, [int]$Step = 10, [int]$Top = 8)
$ErrorActionPreference = 'SilentlyContinue'

function Snap {
    $all = @{}
    Get-Process | Where-Object { $_.Id -ne 0 } | ForEach-Object { $all[$_.Id] = @($_.ProcessName, $_.TotalProcessorTime.TotalMilliseconds, $_.Path) }
    $all
}

# The machine type in an executable's header: on Windows ARM64, x64 and x86 programs run under emulation.
function Build($path) {
    try {
        $file = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite'); $reader = New-Object IO.BinaryReader($file)
        $file.Position = 0x3C; $file.Position = $reader.ReadInt32() + 4; $machine = $reader.ReadUInt16(); $file.Close()
        switch ($machine) { 0xAA64 { 'ARM64' } 0x8664 { 'x64, emulated' } 0x14c { 'x86, emulated' } default { '0x{0:X}' -f $machine } }
    } catch { 'unknown' }
}

$video = Get-CimInstance Win32_VideoController | Select-Object -First 1
"screen {0}x{1}, {2} logical CPUs" -f $video.CurrentHorizontalResolution, $video.CurrentVerticalResolution, (Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors

$rows = @(); $paths = @{}; $before = Snap; $at = Get-Date
for ($done = 0; $done -lt $Seconds; $done += $Step) {
    Start-Sleep -Seconds $Step
    $after = Snap; $now = Get-Date; $ms = ($now - $at).TotalMilliseconds; $use = @{}
    foreach ($id in $after.Keys) {
        if ($before.ContainsKey($id) -and $before[$id][0] -eq $after[$id][0]) {
            $pct = 100 * ($after[$id][1] - $before[$id][1]) / $ms
            if ($pct -gt 0) { $use[$after[$id][0]] += $pct; $paths[$after[$id][0]] = $after[$id][2] }
        }
    }
    $rows += , @($now.ToString('HH:mm:ss'), $use)
    $before = $after; $at = $now
}

$total = @{}
foreach ($row in $rows) { foreach ($name in $row[1].Keys) { $total[$name] += $row[1][$name] } }
$names = @($total.GetEnumerator() | Sort-Object Value -Descending | Select-Object -First $Top | ForEach-Object { $_.Key })
$table = foreach ($row in $rows) {
    $all = ($row[1].Values | Measure-Object -Sum).Sum
    $shown = @($names | ForEach-Object { [double]$row[1][$_] })
    , (@($row[0]) + $shown + @(($all - ($shown | Measure-Object -Sum).Sum), $all))
}
$width = 13
"{0,-9}" -f 'time' + ((($names + 'other', 'TOTAL') | ForEach-Object { "{0,$width}" -f $_.Substring(0, [Math]::Min($width - 1, $_.Length)) }) -join '')
foreach ($line in $table) { "{0,-9}" -f $line[0] + ((1..($line.Count - 1) | ForEach-Object { "{0,$width`:N0}" -f $line[$_] }) -join '') }
foreach ($kind in 'avg', 'max') {
    "{0,-9}" -f $kind + ((1..($names.Count + 2) | ForEach-Object {
        $column = $_; $m = $table | ForEach-Object { $_[$column] } | Measure-Object -Average -Maximum
        "{0,$width`:N0}" -f $(if ($kind -eq 'avg') { $m.Average } else { $m.Maximum })
    }) -join '')
}
"builds: " + (($names | Where-Object { $paths[$_] } | ForEach-Object { "$_ ($(Build $paths[$_]))" }) -join ', ')
Remove-Item $PSCommandPath -Force
