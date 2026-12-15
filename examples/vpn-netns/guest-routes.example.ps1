# Example, untested as a whole: run once in an elevated PowerShell inside the Windows guest,
# after booting with a [[vpn]] socket set in the profile. Adjust the values below for your VPN.
#
# The ordinary adapter (first NIC) keeps the default route. The VPN adapter (second NIC, the
# MAC printed in start-domain's notes: the first NIC's MAC plus the VPN's position) carries only
# the private ranges and the VPN's DNS namespace.
$VpnMac     = '52-54-00-00-00-02'                      # the second NIC, with dashes
$Prefixes   = '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'   # reached through the VPN
$DnsSuffix  = '.corp.example'                          # names under it resolve through VPN DNS
$DnsServers = '192.0.2.53', '192.0.2.54'               # the VPN's resolvers (see the DHCP lease)

$ErrorActionPreference = 'Stop'
$adapter = Get-NetAdapter | Where-Object MacAddress -eq $VpnMac
if (-not $adapter) { throw "No adapter with MAC $VpnMac; boot with a [[vpn]] socket set in the profile." }
if ($adapter.Name -ne 'VPN') { Rename-NetAdapter -Name $adapter.Name -NewName 'VPN' }

# Never let the VPN adapter win the default route; its DHCP router still serves the routes below.
Set-NetIPInterface -InterfaceAlias VPN -AddressFamily IPv4 -AutomaticMetric Disabled -InterfaceMetric 500

# The first NIC's on-link user network is more specific than these ranges, so it is unaffected.
$gateway = (Get-NetIPConfiguration -InterfaceAlias VPN).IPv4DefaultGateway.NextHop
foreach ($prefix in $Prefixes) {
    Get-NetRoute -InterfaceAlias VPN -DestinationPrefix $prefix -ErrorAction SilentlyContinue | Remove-NetRoute -Confirm:$false
    New-NetRoute -InterfaceAlias VPN -DestinationPrefix $prefix -NextHop $gateway -RouteMetric 1 | Out-Null
}

# Name resolution: only the VPN namespace goes to the VPN's servers.
Get-DnsClientNrptRule | Where-Object Namespace -eq $DnsSuffix | Remove-DnsClientNrptRule -Force
Add-DnsClientNrptRule -Namespace $DnsSuffix -NameServers $DnsServers

Get-NetRoute -AddressFamily IPv4 | Where-Object { $_.DestinationPrefix -in (@('0.0.0.0/0') + $Prefixes) } |
    Sort-Object DestinationPrefix, RouteMetric | Format-Table DestinationPrefix, NextHop, InterfaceAlias, RouteMetric
