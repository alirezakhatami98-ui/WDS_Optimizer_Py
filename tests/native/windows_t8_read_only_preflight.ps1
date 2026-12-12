param(
    [string[]]$DriveLetters = @("C", "F")
)

$ErrorActionPreference = "Stop"

function Get-CommandStatus {
    param(
        [string]$Name,
        [scriptblock]$Action
    )

    try {
        $value = & $Action
        if ($null -eq $value) {
            return [ordered]@{ status = "INCONCLUSIVE_EMPTY_OUTPUT"; error_class = $null }
        }
        return [ordered]@{ status = "AVAILABLE"; error_class = $null; value = $value }
    }
    catch {
        $message = $_.Exception.Message
        if ($message -match "access is denied|access denied|unauthorized|permission denied") {
            return [ordered]@{ status = "INACCESSIBLE"; error_class = "access_denied" }
        }
        if ($message -match "not supported|unsupported") {
            return [ordered]@{ status = "UNSUPPORTED"; error_class = "unsupported" }
        }
        if ($message -match "not recognized|not found|cannot find|does not exist") {
            return [ordered]@{ status = "UNAVAILABLE"; error_class = "command_unavailable" }
        }
        return [ordered]@{ status = "INCONCLUSIVE"; error_class = "query_failed" }
    }
}

function Get-QuotaQueryStatus {
    param([string]$Drive)

    $utility = Get-Command "fsutil.exe" -ErrorAction SilentlyContinue
    if ($null -eq $utility) {
        return [ordered]@{
            status = "UNAVAILABLE"
            error_class = "command_unavailable"
            returncode = $null
            output_present = $false
        }
    }

    try {
        $lines = @(& $utility.Source quota query ($Drive + ":") 2>&1)
        $code = $LASTEXITCODE
        $text = ($lines | ForEach-Object { "$_" }) -join "`n"
        $lower = $text.ToLowerInvariant()
        if ($lower -match "access is denied|access denied|unauthorized|permission denied") {
            $status = "INACCESSIBLE"
            $errorClass = "access_denied"
        }
        elseif ($lower -match "not supported|unsupported") {
            $status = "UNSUPPORTED"
            $errorClass = "unsupported"
        }
        elseif ($lower -match "not recognized|not found|cannot find|does not exist") {
            $status = "UNAVAILABLE"
            $errorClass = "command_unavailable"
        }
        elseif ($code -ne 0) {
            $status = "INCONCLUSIVE"
            $errorClass = "query_failed"
        }
        elseif ([string]::IsNullOrWhiteSpace($text)) {
            $status = "INCONCLUSIVE_EMPTY_OUTPUT"
            $errorClass = $null
        }
        else {
            $status = "AVAILABLE_OUTPUT_REDACTED"
            $errorClass = $null
        }
        return [ordered]@{
            status = $status
            error_class = $errorClass
            returncode = $code
            output_present = -not [string]::IsNullOrWhiteSpace($text)
        }
    }
    catch {
        $message = $_.Exception.Message
        $status = if ($message -match "access is denied|access denied|unauthorized|permission denied") {
            "INACCESSIBLE"
        }
        elseif ($message -match "not supported|unsupported") {
            "UNSUPPORTED"
        }
        else {
            "INCONCLUSIVE"
        }
        $errorClass = if ($status -eq "INACCESSIBLE") {
            "access_denied"
        }
        elseif ($status -eq "UNSUPPORTED") {
            "unsupported"
        }
        else {
            "query_failed"
        }
        return [ordered]@{
            status = $status
            error_class = $errorClass
            returncode = $null
            output_present = $false
        }
    }
}

$letters = @()
foreach ($item in $DriveLetters) {
    foreach ($part in "$item".Split(",")) {
        $letters += $part.Trim().TrimEnd(":").ToUpperInvariant()
    }
}
$letters = @($letters | Select-Object -Unique)
if ($letters.Count -eq 0 -or @($letters | Where-Object { $_ -notmatch "^[A-Z]$" }).Count -gt 0) {
    [Console]::Error.WriteLine("DriveLetters must contain only single drive letters.")
    exit 2
}

$osResult = Get-CommandStatus "Win32_OperatingSystem" {
    Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop |
        Select-Object -First 1 Caption, Version, BuildNumber, OSArchitecture
}
$osFacts = $null
$machineFacts = $null
$machineResult = [ordered]@{
    status = "NOT TESTED"
    error_class = $null
}
if ($osResult.status -eq "AVAILABLE") {
    $osFacts = [ordered]@{
        edition = $osResult.value.Caption
        version = $osResult.value.Version
        build = $osResult.value.BuildNumber
        architecture = $osResult.value.OSArchitecture
    }
}
$machineResult = Get-CommandStatus "Win32_ComputerSystem" {
    Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop |
        Select-Object -First 1 Manufacturer, Model
}
if ($machineResult.status -eq "AVAILABLE") {
    $machineFacts = [ordered]@{
        manufacturer = $machineResult.value.Manufacturer
        model = $machineResult.value.Model
    }
}

$currentSid = $null
$elevation = "UNKNOWN"
try {
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $currentSid = $identity.User.Value
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class WdsT8TokenElevation {
    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool GetTokenInformation(
        IntPtr token, int informationClass, IntPtr information,
        int informationLength, out int returnLength);
    public static bool IsElevated(IntPtr token) {
        IntPtr buffer = Marshal.AllocHGlobal(sizeof(int));
        try {
            int returned;
            if (!GetTokenInformation(token, 20, buffer, sizeof(int), out returned))
                throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            return Marshal.ReadInt32(buffer) != 0;
        }
        finally {
            Marshal.FreeHGlobal(buffer);
        }
    }
}
"@ -ErrorAction Stop | Out-Null
    if ([WdsT8TokenElevation]::IsElevated($identity.Token)) {
        $elevation = "ELEVATED"
    }
    else {
        $elevation = "NON_ELEVATED"
    }
}
catch {
    $currentSid = $null
}

$physicalDiskInventoryStatus = "INCONCLUSIVE"
$physicalDiskInventory = @()
try {
    $physicalDiskInventory = @(
        Get-Disk -ErrorAction Stop | ForEach-Object {
            [ordered]@{
                number = $_.Number
                model = $_.FriendlyName
                bus_type = [string]$_.BusType
                size_bytes = $_.Size
                is_boot = $_.IsBoot
                is_system = $_.IsSystem
                operational_status = @($_.OperationalStatus | ForEach-Object { [string]$_ })
            }
        }
    )
    if ($physicalDiskInventory.Count -gt 0) {
        $physicalDiskInventoryStatus = "AVAILABLE"
    }
    else {
        $physicalDiskInventoryStatus = "INCONCLUSIVE_EMPTY_OUTPUT"
    }
}
catch {
    $physicalDiskInventoryStatus = "INCONCLUSIVE"
}

$volumes = @()
foreach ($letter in $letters) {
    $logical = $null
    $volumeHealth = "UNKNOWN"
    $diskNumbers = $null
    $diskFacts = @()
    $logicalResult = Get-CommandStatus "Win32_LogicalDisk" {
        Get-CimInstance -ClassName Win32_LogicalDisk -Filter ("DeviceID='" + $letter + ":'") -ErrorAction Stop |
            Select-Object -First 1 DeviceID, DriveType, FileSystem, Size, FreeSpace
    }
    if ($logicalResult.status -eq "AVAILABLE") {
        $logical = $logicalResult.value
    }

    try {
        $volume = Get-Volume -DriveLetter $letter -ErrorAction Stop | Select-Object -First 1
        if ($null -ne $volume) {
            $volumeHealth = [string]$volume.HealthStatus
        }
    }
    catch {
        $volumeHealth = "UNKNOWN"
    }

    try {
        $partitions = @(Get-Partition -DriveLetter $letter -ErrorAction Stop)
        $diskNumbers = @($partitions | Select-Object -ExpandProperty DiskNumber -Unique)
        foreach ($number in $diskNumbers) {
            $disk = Get-Disk -Number $number -ErrorAction Stop
            $diskFacts += [ordered]@{
                number = $disk.Number
                model = $disk.FriendlyName
                bus_type = [string]$disk.BusType
                size_bytes = $disk.Size
                is_boot = $disk.IsBoot
                is_system = $disk.IsSystem
                operational_status = @($disk.OperationalStatus | ForEach-Object { [string]$_ })
            }
        }
    }
    catch {
        $diskNumbers = $null
        $diskFacts = @()
    }

    $driveType = $null
    if ($logical) {
        $driveType = switch ([int]$logical.DriveType) {
            3 { "Fixed" }
            2 { "Removable" }
            4 { "Network" }
            5 { "Optical" }
            default { "Unknown" }
        }
    }
    $volumes += [ordered]@{
        drive_letter = ($letter + ":")
        query_status = $logicalResult.status
        filesystem = if ($logical) { $logical.FileSystem } else { $null }
        drive_type = $driveType
        capacity_bytes = if ($logical) { $logical.Size } else { $null }
        free_bytes = if ($logical) { $logical.FreeSpace } else { $null }
        health = $volumeHealth
        physical_disk_numbers = $diskNumbers
        physical_disks = @($diskFacts)
        quota_query = Get-QuotaQueryStatus $letter
    }
}

$commandNames = @("New-VHD", "Get-VHD", "Mount-VHD", "Dismount-VHD", "Get-Partition", "Get-Disk", "Get-Volume", "Get-WindowsOptionalFeature")
$availableCommands = @()
foreach ($name in $commandNames) {
    $found = Get-Command -Name $name -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) {
        $availableCommands += [ordered]@{
            name = $name
            source = $found.Source
            module = $found.ModuleName
        }
    }
}
$modules = @(Get-Module -ListAvailable -Name Hyper-V, Dism | Select-Object -ExpandProperty Name -Unique)

$features = @()
foreach ($featureName in @("Microsoft-Hyper-V", "Containers", "Containers-DisposableClientVM")) {
    $featureCommand = Get-Command Get-WindowsOptionalFeature -ErrorAction SilentlyContinue
    if ($null -eq $featureCommand) {
        $features += [ordered]@{
            name = $featureName
            status = "UNAVAILABLE"
            error_class = "command_unavailable"
            state = $null
        }
        continue
    }
    try {
        $feature = Get-WindowsOptionalFeature -Online -FeatureName $featureName -ErrorAction Stop
        $features += [ordered]@{
            name = $featureName
            status = "AVAILABLE"
            error_class = $null
            state = [string]$feature.State
        }
    }
    catch {
        $message = $_.Exception.Message
        $status = if ($message -match "access is denied|access denied|unauthorized|permission denied") {
            "INACCESSIBLE"
        }
        else {
            "INCONCLUSIVE"
        }
        $errorClass = if ($status -eq "INACCESSIBLE") { "access_denied" } else { "query_failed" }
        $features += [ordered]@{
            name = $featureName
            status = $status
            error_class = $errorClass
            state = $null
        }
    }
}

$result = [ordered]@{
    schema = "wds-p2-t8-read-only-preflight-v1"
    result = "INCONCLUSIVE"
    collected_utc = [DateTime]::UtcNow.ToString("o")
    os_query_status = $osResult.status
    operating_system = $osFacts
    machine_query_status = $machineResult.status
    machine = $machineFacts
    current_identity_sid = $currentSid
    elevation_state = $elevation
    physical_disk_inventory_status = $physicalDiskInventoryStatus
    physical_disks = @($physicalDiskInventory)
    volumes = @($volumes)
    available_commands = @($availableCommands)
    available_modules = @($modules)
    feature_visibility = @($features)
    side_effects = @()
}

ConvertTo-Json -InputObject $result -Depth 10 -Compress
