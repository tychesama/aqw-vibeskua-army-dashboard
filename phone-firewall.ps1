param(
    [Parameter(Mandatory=$true)][System.Net.IPAddress]$Laptop,
    [Parameter(Mandatory=$true)][System.Net.IPAddress]$Phone,
    [switch]$Check
)
$ErrorActionPreference = 'Stop'
$name = 'VibeSkua-ArmyMonitor-Phone-8765'
$port = 8765
try {
    if ($Phone.AddressFamily.ToString() -ne 'InterNetwork' -or $Laptop.AddressFamily.ToString() -ne 'InterNetwork' -or $Phone.Equals($Laptop)) { throw 'Use distinct IPv4 addresses.' }
    $local = @(Get-NetIPAddress -AddressFamily IPv4 -IPAddress ($Laptop.ToString()))
    if ($local.Count -ne 1 -or $local[0].PrefixLength -lt 1 -or $local[0].PrefixLength -gt 30) { throw 'Laptop Wi-Fi address is no longer assigned.' }
    $index = $local[0].InterfaceIndex
    $wireless = @([Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | Where-Object {
        $_.NetworkInterfaceType -eq 'Wireless80211' -and $_.OperationalStatus -eq 'Up' -and $_.GetIPProperties().GetIPv4Properties().Index -eq $index
    })
    if ($wireless.Count -ne 1 -or -not ((Get-NetConnectionProfile -InterfaceIndex $index).NetworkCategory -contains 'Private')) { throw 'Windows Wi-Fi must be on a trusted Private network.' }
    $a = $Laptop.GetAddressBytes(); $b = $Phone.GetAddressBytes()
    $bits = $local[0].PrefixLength
    for ($i = 0; $i -lt 4; $i++) {
        $width = [Math]::Min(8,[Math]::Max(0,$bits - 8 * $i))
        $mask = (255 -shl (8 - $width)) -band 255
        if (($a[$i] -band $mask) -ne ($b[$i] -band $mask)) { throw 'The phone is not on the same Wi-Fi subnet.' }
    }
    $alias = $local[0].InterfaceAlias
    $existing = Get-NetFirewallRule -Name $name -PolicyStore ActiveStore -ErrorAction SilentlyContinue
    if ($existing -and $existing.Enabled -eq 'True' -and $existing.Direction -eq 'Inbound' -and $existing.Action -eq 'Allow' -and $existing.Profile -eq 'Private') {
        $addresses = Get-NetFirewallAddressFilter -AssociatedNetFirewallRule $existing
        $ports = Get-NetFirewallPortFilter -AssociatedNetFirewallRule $existing
        $interface = Get-NetFirewallInterfaceFilter -AssociatedNetFirewallRule $existing
        if (($addresses.LocalAddress -join '') -in @($Laptop.ToString(), "$Laptop/32") -and
            ($addresses.RemoteAddress -join '') -in @($Phone.ToString(), "$Phone/32") -and
            $ports.Protocol -eq 'TCP' -and ($ports.LocalPort -join '') -eq "$port" -and
            ($interface.InterfaceAlias -join '') -eq $alias) { exit 0 }
    }
    if ($Check) { exit 1 }
    Remove-NetFirewallRule -Name $name -PolicyStore PersistentStore -ErrorAction SilentlyContinue
    New-NetFirewallRule -Name $name -DisplayName 'Army Monitor - one phone' -Direction Inbound -Action Allow `
        -Enabled True -Profile Private -Protocol TCP -LocalPort $port -LocalAddress ($Laptop.ToString()) `
        -RemoteAddress ($Phone.ToString()) -InterfaceAlias $alias -PolicyStore PersistentStore | Out-Null
    if (-not (Get-NetFirewallRule -Name $name -PolicyStore ActiveStore -ErrorAction SilentlyContinue)) { throw 'The firewall rule is not active; check Windows firewall policy.' }
    exit 0
} catch {
    if (-not $Check) { [Console]::Error.WriteLine($_.Exception.Message) }
    exit 1
}
