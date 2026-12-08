param([string]$Iso, [string]$Firmware, [string]$DataDirectory, [string]$InstallDirectory, [switch]$DownloadFirmware, [switch]$NoGui,
    [string]$LogDirectory, [string]$ErrorFile, [string]$DiscKey)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = Split-Path $PSScriptRoot -Parent
$install = if ($InstallDirectory) { (Resolve-Path -LiteralPath $InstallDirectory).Path } else { $root }
. "$PSScriptRoot/setup-common.ps1"
function Select-Input([string]$Title, [string]$Filter) {
    if ($NoGui) { throw "Missing input: $Title" }
    Add-Type -AssemblyName System.Windows.Forms
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    try {
        $dialog.Title = $Title; $dialog.Filter = $Filter
        if ($dialog.ShowDialog() -ne 'OK') { throw 'Setup cancelled.' }
        return $dialog.FileName
    } finally { $dialog.Dispose() }
}
try {
    if (-not $Iso) { $Iso = Select-Input 'Choose your Haze USA disc ISO' 'PS3 disc ISO (*.iso)|*.iso' }
    $Iso = (Resolve-Path -LiteralPath $Iso).Path
    if (-not $DataDirectory) { $DataDirectory = Join-Path $install 'local/user-data' }
    $data = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DataDirectory)
    if ($data -match '[\r\n]') { throw 'The data path must not contain a newline.' }
    Assert-HazeDataPathLength $data
    $config = Join-Path $install 'launcher.ini'
    # Earlier attempts that failed before this cleanup existed left their
    # prepared disc, RPCS3 and firmware behind (several GB each). Keep only the
    # one the current configuration uses.
    try { $stale = Remove-HazeSetupAttempts $data @(Get-HazeConfiguredAttempt $config $data) } catch { $stale = 0 }
    if ($stale) { Write-Output "Removed $stale incomplete earlier setup attempt(s)." }
    $attempt = Join-Path $data ('setup-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $attempt -Force | Out-Null
    # RPCS3 works in a short per-user folder (%LOCALAPPDATA%\Haze Recomp\work),
    # never inside the install folder: its firmware tree nests ~90 characters
    # deep, it crashes on paths with characters outside the system code page
    # (for example Japanese on English Windows), and it refuses to run from
    # %TEMP%. Its inputs are copied in; only its outputs are copied back.
    $work = New-HazeSetupWork
    if (-not $Firmware) {
        if (-not $DownloadFirmware -and -not $NoGui) {
            Add-Type -AssemblyName System.Windows.Forms
            $choice = [Windows.Forms.MessageBox]::Show('Download PS3 firmware directly from Sony? Choose No to use a local PS3UPDAT.PUP file.', 'Haze first-run setup', 'YesNoCancel')
            if ($choice -eq 'Cancel') { throw 'Setup cancelled.' }
            $DownloadFirmware = $choice -eq 'Yes'
        }
        if ($DownloadFirmware) {
            $lock = Get-Content -LiteralPath "$root/tools/firmware.json" -Raw | ConvertFrom-Json
            $Firmware = Join-Path $work 'PS3UPDAT.PUP'
            Write-Output "Downloading PS3 firmware $($lock.version) from Sony..."
            # Sony's HTTPS support page links this HTTP CDN URL. The release
            # pins SHA-256; reject errors/tampering before running the helper.
            Save-HazeUrl $lock.url "$Firmware.partial"
            if ((Get-FileHash -LiteralPath "$Firmware.partial").Hash -ne $lock.sha256) { throw 'Sony firmware checksum mismatch. No firmware was installed.' }
            Move-Item -LiteralPath "$Firmware.partial" -Destination $Firmware
        } else { $Firmware = Select-Input 'Choose your PS3 firmware update' 'PS3 firmware (*.pup)|*.pup' }
    }
    $Firmware = (Resolve-Path -LiteralPath $Firmware).Path
    $stream = [IO.File]::OpenRead($Firmware)
    try { $magic = New-Object byte[] 8; $read = $stream.Read($magic,0,8) } finally { $stream.Dispose() }
    if ($read -ne 8 -or [Text.Encoding]::ASCII.GetString($magic) -ne 'SCEUF' + [char]0 + [char]0 + [char]0) { throw 'Invalid firmware: choose a PS3 PS3UPDAT.PUP file.' }
    $tools = Join-Path $root 'tools'
    $sevenZip = Join-Path $tools '7zip/7z.exe'
    $rpcs3 = Join-Path $work 'rpcs3'
    if (-not (Test-Path -LiteralPath $sevenZip)) { throw 'Bundled 7-Zip is missing. Reinstall or re-extract the complete release ZIP.' }
    Write-Output 'Downloading the verified setup helper from RPCS3...'
    $helper = (Get-Content -LiteralPath "$tools/release-tools.json" -Raw | ConvertFrom-Json).rpcs3
    $helperArchive = Join-Path $work 'rpcs3.7z'
    Receive-HazeDownload $helper.url $helper.sha256 $helperArchive
    Invoke-HazeHelper $sevenZip @('x',$helperArchive,"-o$rpcs3",'-y','-bsp0') $attempt "$attempt/helper-extract"
    if (-not (Test-Path -LiteralPath "$rpcs3/rpcs3.exe")) { throw 'RPCS3 download did not contain its executable.' }
    # RPCS3 explicitly rejects app-local MSVC DLLs. Let it use the supported
    # system runtime, installing Microsoft's signed redistributable if needed.
    Install-HazeSystemRuntime "$tools/vc-runtime.json" $attempt
    $env:RPCS3_CONFIG_DIR = "$rpcs3/portable"
    # Override inherited RPCS3_CONFIG_DIR and any installed RPCS3 configuration.
    New-Item -ItemType Directory -Path "$rpcs3/portable/log" -Force | Out-Null
    $installed = Join-Path $rpcs3 'portable\dev_flash'
    $flash = Join-Path $attempt 'dev_flash'
    $disc = Join-Path $attempt 'disc'
    Write-Output 'Extracting disc files...'
    Invoke-HazeHelper $sevenZip @('x','-tIso',$Iso,'PS3_GAME/*',"-o$disc",'-y','-bsp0') $attempt "$attempt/extract" 1800
    Assert-HazeDisc $disc
    if (Test-HazeEncryptedDisc $Iso $disc) {
        Write-Output 'The disc image is encrypted (a Redump dump); looking for its disc key...'
        $selectedKey = Select-HazeDiscKey $Iso $DiscKey
        Write-Output "Decrypting the disc with the key from $($selectedKey.Source)..."
        $bytes = Expand-HazeEncryptedDisc $Iso $disc $selectedKey.Key
        Write-Output ('Decrypted {0:N1} GB; every game file matches the supported disc.' -f ($bytes / 1GB))
    }
    if (-not (Test-HazeOriginalEboot $disc)) {
        Write-Output 'EBOOT.BIN differs from the original disc (re-signed dump); checking the decrypted executable instead.'
        Write-Output (Get-HazeEbootSummary $disc)
    }
    if (Copy-HazeDecryptedEboot $disc) { Write-Output 'EBOOT.BIN is already decrypted; checking it directly.' }
    else {
        Write-Output 'Decrypting the supported executable...'
        $encrypted = Join-Path $work 'EBOOT.BIN'
        Copy-Item -LiteralPath (Join-Path $disc 'PS3_GAME\USRDIR\EBOOT.BIN') -Destination $encrypted -Force
        Invoke-HazeHelper "$rpcs3/rpcs3.exe" @('--decrypt',$encrypted,'--stdout','--stderr') $rpcs3 "$attempt/decrypt"
        if (Test-Path -LiteralPath (Join-Path $work 'EBOOT.ELF') -PathType Leaf) {
            Copy-Item -LiteralPath (Join-Path $work 'EBOOT.ELF') -Destination (Join-Path $disc 'PS3_GAME\USRDIR\EBOOT.ELF') -Force
        }
    }
    Assert-HazeElf "$disc/PS3_GAME/USRDIR/EBOOT.ELF"
    Write-Output 'Installing user-supplied firmware...'
    # This pinned RPCS3 build can fail-fast during headless shutdown *after*
    # successful extraction. Accept that one status only with exact decoder
    # hashes below; missing, corrupt and unsupported firmware still fail closed.
    # Only the two decoders the game reads are kept from the installed firmware.
    $pup = Join-Path $work 'PS3UPDAT.PUP'
    if ($Firmware -ne $pup) { Copy-Item -LiteralPath $Firmware -Destination $pup -Force }
    Invoke-HazeHelper "$rpcs3/rpcs3.exe" @('--headless','--installfw',$pup,'--stdout','--stderr') $rpcs3 "$attempt/firmware" 600 @(0,-1073740791)
    $decoders = @{
        'flashATRAC.pic' = '1edf54e1323dd736b71958ca56307d536dedc7c05ccb0dd3b2a3be1af5b50e30'
        'flashMP3.pic' = 'adbd993483a41f53c994e080665fb5fbf36af783956d0e4ded30057b8b4e894a'
    }
    $external = Join-Path $flash 'sys\external'
    New-Item -ItemType Directory -Path $external -Force | Out-Null
    foreach ($file in $decoders.Keys) {
        $source = Join-Path $installed "sys\external\$file"
        if (-not (Test-Path -LiteralPath $source -PathType Leaf) -or
            (Get-FileHash -LiteralPath $source).Hash -ne $decoders[$file]) {
            throw "Unsupported or incomplete firmware decoder: $file. Use the supported Sony download. See $attempt/firmware.*.log"
        }
        Copy-Item -LiteralPath $source -Destination (Join-Path $external $file)
        if ((Get-FileHash -LiteralPath (Join-Path $external $file)).Hash -ne $decoders[$file]) { throw "Could not copy firmware decoder $file." }
    }
    Close-HazeSetupWork $work $attempt
    $work = $null
    # Configuration is switched only after all preparation succeeds. Existing
    # saves and customized launcher settings are retained by the INI API.
    Add-Type @'
using System.Runtime.InteropServices;
public static class HazeSetupIni {
    [DllImport("kernel32", CharSet=CharSet.Unicode, SetLastError=true)]
    public static extern bool WritePrivateProfileString(string section, string key, string value, string path);
}
'@
    $pending = "$config.setup-$([Guid]::NewGuid().ToString('N'))"
    $contents = if (Test-Path -LiteralPath $config) { [IO.File]::ReadAllText($config, [Text.Encoding]::UTF8) } else { "[Launcher]`r`n" }
    [IO.File]::WriteAllText($pending, $contents, [Text.Encoding]::Unicode)
    foreach ($setting in @(@('DiscDirectory',$disc), @('Firmware',$flash))) {
        if (-not [HazeSetupIni]::WritePrivateProfileString('Launcher',$setting[0],$setting[1],$pending)) { throw 'Cannot write launcher configuration.' }
    }
    # Use UTF-16 for the Windows INI API, then the launcher's UTF-8 format.
    $contents = [IO.File]::ReadAllText($pending, [Text.Encoding]::Unicode)
    [IO.File]::WriteAllText($pending, $contents, [Text.UTF8Encoding]::new($false))
    if (Test-Path -LiteralPath $config) { [IO.File]::Replace($pending,$config,"$config.before-setup") }
    else { [IO.File]::Move($pending,$config) }
    # The previous prepared copy is no longer referenced.
    try { Remove-HazeSetupAttempts $data @($attempt) | Out-Null } catch { Write-Output "Could not remove an earlier setup folder: $($_.Exception.Message)" }
    Write-Output "Setup complete. Launch HazeLauncher.exe. Logs and prepared files: $attempt"
} catch {
    $failure = $_
    Write-Error $failure -ErrorAction Continue
    if ($ErrorFile) { try { [IO.File]::WriteAllText($ErrorFile, $failure.Exception.Message) } catch { } }
    # Keep the logs, drop this attempt's prepared files so a retry does not
    # accumulate copies; never remove the folder the configuration uses.
    if ($work) { try { Close-HazeSetupWork $work $attempt } catch { Write-Error "Could not remove $work : $($_.Exception.Message)" -ErrorAction Continue } }
    if ($attempt -and (Test-Path -LiteralPath $attempt)) {
        try {
            Save-HazeSetupLogs $attempt $LogDirectory
            if ((Get-HazeConfiguredAttempt $config $data) -ne $attempt) { Remove-Item -LiteralPath $attempt -Recurse -Force }
        } catch { Write-Error "Could not remove $attempt : $($_.Exception.Message)" -ErrorAction Continue }
    }
    if (-not $NoGui) {
        Add-Type -AssemblyName System.Windows.Forms
        [Windows.Forms.MessageBox]::Show($failure.Exception.Message, 'Haze setup failed') | Out-Null
    }
    exit 1
}
