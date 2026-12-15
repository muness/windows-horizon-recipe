# Run once in an elevated PowerShell in the Windows guest (guest-ps does this).
#
# `virsh shutdown` and the host-shutdown service press the VM's ACPI power button. Windows
# decides what that does, and on the reference guest it did NOT shut down: the guest logged
# no shutdown event and stayed up for minutes. Setting the power-button action to "Shut down"
# made the same request work within seconds. The setting is stored in the power scheme and
# survived a reboot.
#
# The setting is hidden from the Power Options UI on some systems, hence the GUID.
$button = '7648efa3-dd9c-4e3e-b566-50f929386280'   # Power buttons and lid > Power button action
$shutdown = 3                                       # 0 nothing, 1 sleep, 2 hibernate, 3 shut down
powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS $button $shutdown
powercfg /setdcvalueindex SCHEME_CURRENT SUB_BUTTONS $button $shutdown
powercfg /setactive SCHEME_CURRENT
powercfg /qh SCHEME_CURRENT SUB_BUTTONS $button | Select-String 'Current'
