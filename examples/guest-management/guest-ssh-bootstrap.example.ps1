# Run once in an elevated PowerShell inside the Windows guest. It enables OpenSSH Server for
# key-only logins from the host through QEMU's user network (the ordinary NIC): the host
# forwards a loopback port to guest port 22 and the firewall rule accepts only the user
# network's gateway address, 10.0.2.2, so nothing is reachable from a VPN adapter.
# Replace the key below with your agent's public key (the .pub file's first two fields).
$PublicKey = 'ssh-ed25519 AAAA...replace-me... guest-agent'
$ErrorActionPreference = 'Stop'

if ((Get-WindowsCapability -Online -Name 'OpenSSH.Server*').State -ne 'Installed') {
    Add-WindowsCapability -Online -Name 'OpenSSH.Server~~~~0.0.1.0' | Out-Null
}
Set-Service sshd -StartupType Automatic
Start-Service sshd   # the first start writes ProgramData\ssh\sshd_config

$config = "$env:ProgramData\ssh\sshd_config"
(Get-Content $config) -replace '^#?PasswordAuthentication .*', 'PasswordAuthentication no' | Set-Content $config -Encoding ascii

# Administrators read this file; other accounts read their own authorized_keys.
$admin = "$env:ProgramData\ssh\administrators_authorized_keys"
Set-Content -Path $admin -Value $PublicKey -Encoding ascii
icacls.exe $admin /inheritance:r /grant 'Administrators:F' /grant 'SYSTEM:F' | Out-Null
$userSsh = "$env:USERPROFILE\.ssh"
New-Item -ItemType Directory -Force $userSsh | Out-Null
Set-Content -Path "$userSsh\authorized_keys" -Value $PublicKey -Encoding ascii

# Commands run in Windows PowerShell rather than cmd.exe.
New-ItemProperty -Path 'HKLM:\SOFTWARE\OpenSSH' -Name DefaultShell -PropertyType String -Force `
    -Value 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' | Out-Null

if (-not (Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -DisplayName 'OpenSSH Server (host only)' `
        -Direction Inbound -Protocol TCP -LocalPort 22 -Action Allow | Out-Null
}
Set-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -RemoteAddress 10.0.2.2 -Profile Any -Enabled True

# Make the VM's ACPI power button shut Windows down, so `virsh shutdown` and the host-shutdown
# service work (see guest-power-button.ps1).
$button = '7648efa3-dd9c-4e3e-b566-50f929386280'
powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS $button 3
powercfg /setdcvalueindex SCHEME_CURRENT SUB_BUTTONS $button 3
powercfg /setactive SCHEME_CURRENT

Restart-Service sshd
Get-Service sshd | Format-List Name, Status, StartType
whoami
