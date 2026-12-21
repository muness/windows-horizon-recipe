# What the newest Amazon WorkSpaces (DCV) session in this guest negotiated: transport, decoder,
# stream size and frame rate, from the client's own log. Read-only; identifiers are masked.
# Run through guest-ps while, or after, a session is connected.
$ErrorActionPreference = 'SilentlyContinue'
$logs = "$env:LOCALAPPDATA\Amazon Web Services\Amazon WorkSpaces\Logs\dcv"
$log = Get-ChildItem "$logs\DCV_*.log" | Where-Object { Select-String -Path $_.FullName -Pattern 'layer Frame\) started' -Quiet } |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $log) { "No streaming session in $logs"; Remove-Item $PSCommandPath -Force; exit 1 }

function Count($pattern) { @(Select-String -Path $log.FullName -Pattern $pattern).Count }
function Lines($pattern, $first) {
    Select-String -Path $log.FullName -Pattern $pattern | Select-Object -First $first | ForEach-Object {
        $line = $_.Line -replace '^\S+T(\S+)Z \[\d+\] \[\d+\] (\[\w+\]) \[[\d\.]+\] \[DCV-SDK\] ', '$1 $2 '
        $line = $line -replace '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{20,}', '<id>' -replace '(?i)(token|session.?id|user\w*)"?\s*[:=]\s*"?[^\s",}]+', '$1=<masked>'
        if ($line.Length -gt 200) { $line.Substring(0, 200) } else { $line }
    }
}

"log: $($log.Name), last written $($log.LastWriteTime.ToString('HH:mm:ss'))"
# A session that connects over QUIC and then opens TCP streams fell back to TCP.
"transport: connected over QUIC {0} time(s), aborted {1}, TCP streams opened {2}" -f (Count 'connected to .* over Quic'), (Count 'Connection aborted'), (Count 'TCP stream connected')
Lines 'Stream closing|Connection aborted' 2
Lines 'Hardware H\.264 decoder|Dx11Device|Preferred h264 decoder' 3
Lines 'Received server display layout:' 1
Lines 'DisplayChannel - Codec \d' 4
"frame rate by minute (latest last):"
Select-String -Path $log.FullName -Pattern 'DcvMetrics - (FPS: \d+ \(total \d+, average [\d\.]+)\S*; (network latency: \d+ ms)' | Select-Object -Last 5 |
    ForEach-Object { '  ' + $_.Line.Substring(11, 8) + 'Z  ' + $_.Matches[0].Groups[1].Value.Split('.')[0] + ')  ' + $_.Matches[0].Groups[2].Value }
Remove-Item $PSCommandPath -Force
