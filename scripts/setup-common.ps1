$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1 on older Windows builds can default to TLS 1.0,
# which GitHub and Microsoft's download servers refuse.
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
# Windows PowerShell treats [ and ] in Invoke-WebRequest -OutFile and in
# Start-Process -WorkingDirectory/-Redirect* paths as wildcards, so an install
# folder such as "D:\[Games]\Haze" fails with "Unable to find the specified
# file". These helpers use .NET directly, which takes every path literally.
function Save-HazeUrl([string]$Url, [string]$Path) {
    $Path = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
    $request = [Net.WebRequest]::Create($Url)
    $request.Timeout = 120000
    if ($request -is [Net.HttpWebRequest]) { $request.ReadWriteTimeout = 120000 }
    $response = $request.GetResponse()
    try {
        $source = $response.GetResponseStream()
        $target = [IO.File]::Create($Path)
        try { $source.CopyTo($target, 1MB) } finally { $target.Dispose(); $source.Dispose() }
    } finally { $response.Dispose() }
}
function Receive-HazeDownload([string]$Url, [string]$Sha256, [string]$Destination) {
    if ($Sha256 -notmatch '^[a-fA-F0-9]{64}$') { throw 'Invalid download checksum.' }
    Save-HazeUrl $Url "$Destination.partial"
    if ((Get-FileHash -LiteralPath "$Destination.partial" -Algorithm SHA256).Hash -ne $Sha256) {
        throw 'Setup download checksum mismatch. The downloaded file was not used.'
    }
    Move-Item -LiteralPath "$Destination.partial" -Destination $Destination
}
function Test-HazeSystemRuntime([version]$Minimum) {
    foreach ($name in @('msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll', 'vcruntime140.dll', 'vcruntime140_1.dll')) {
        $file = Join-Path ([Environment]::SystemDirectory) $name
        if (-not (Test-Path -LiteralPath $file)) { return $false }
        $version = (Get-Item -LiteralPath $file).VersionInfo.FileVersion
        if ([version]$version -lt $Minimum) { return $false }
    }
    return $true
}
function Install-HazeSystemRuntime([string]$LockFile, [string]$Directory) {
    $runtime = Get-Content -LiteralPath $LockFile -Raw | ConvertFrom-Json
    if (Test-HazeSystemRuntime ([version]$runtime.version)) { return }
    Write-Output 'Installing the Microsoft Visual C++ runtime (Windows may ask for administrator approval)...'
    $installer = Join-Path $Directory 'VC_redist.x64.exe'
    Receive-HazeDownload $runtime.url $runtime.sha256 $installer
    $signature = Get-AuthenticodeSignature -LiteralPath $installer
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') {
        throw 'The Microsoft runtime download has an invalid publisher signature.'
    }
    $process = Start-Process -FilePath $installer -ArgumentList '/install /quiet /norestart' -Verb RunAs -WindowStyle Hidden -PassThru
    $handle = $process.Handle
    try {
        if (-not $process.WaitForExit(600000)) { throw 'The Microsoft runtime installer has not completed. Finish it, then retry Haze installation.' }
        $process.WaitForExit()
        if ($process.ExitCode -notin @(0,3010,1638)) { throw "Microsoft runtime installation failed ($($process.ExitCode))." }
    } finally { $process.Dispose() }
    if (-not (Test-HazeSystemRuntime ([version]$runtime.version))) { throw 'Microsoft runtime files are not ready. Restart Windows, then retry Haze installation.' }
}
function Read-HazeSfo([string]$Path) {
    $data = [IO.File]::ReadAllBytes($Path)
    if ($data.Length -lt 20 -or [BitConverter]::ToUInt32($data, 0) -ne 0x46535000) {
        throw 'Unreadable PARAM.SFO. Supply a decrypted PS3 disc ISO, not an encrypted dump.'
    }
    $keys = [long][BitConverter]::ToUInt32($data, 8)
    $values = [long][BitConverter]::ToUInt32($data, 12)
    $count = [long][BitConverter]::ToUInt32($data, 16)
    if ($count -gt 1024 -or 20 + 16*$count -gt $data.Length -or $keys -ge $data.Length -or $values -ge $data.Length) { throw 'Truncated PARAM.SFO.' }
    $result = @{}
    for ($i = 0; $i -lt $count; $i++) {
        $entry = 20 + 16*$i
        $key = $keys + [BitConverter]::ToUInt16($data, $entry)
        $size = [long][BitConverter]::ToUInt32($data, $entry+4)
        $offset = $values + [BitConverter]::ToUInt32($data, $entry+12)
        if ($key -ge $values -or $offset+$size -gt $data.Length -or $size -eq 0) { throw 'Invalid PARAM.SFO bounds.' }
        $end = $key
        while ($end -lt $values -and $data[$end] -ne 0) { $end++ }
        if ($end -eq $values) { throw 'Invalid PARAM.SFO key.' }
        $name = [Text.Encoding]::UTF8.GetString($data, $key, $end-$key)
        if ($result.ContainsKey($name)) { throw 'Duplicate PARAM.SFO key.' }
        $result[$name] = [Text.Encoding]::UTF8.GetString($data, $offset, $size).TrimEnd([char]0)
    }
    return $result
}
function Assert-HazeDisc([string]$Disc) {
    $sfo = Read-HazeSfo (Join-Path $Disc 'PS3_GAME/PARAM.SFO')
    if ($sfo.TITLE_ID -ne 'BLUS30094' -or $sfo.VERSION -ne '01.02' -or $sfo.APP_VER -ne '01.00') {
        throw "Unsupported disc: $($sfo.TITLE_ID), version $($sfo.VERSION), application $($sfo.APP_VER). Requires BLUS30094 01.02 / 01.00."
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Disc 'PS3_GAME/USRDIR/EBOOT.BIN') -PathType Leaf)) {
        throw 'The disc image has no PS3_GAME/USRDIR/EBOOT.BIN.'
    }
}
# Many dumps of the supported disc carry a re-signed EBOOT.BIN (for older or
# custom firmware) that decrypts to the same executable. The decrypted ELF
# (Assert-HazeElf) is the authority; this only tells the logs which one it was.
function Test-HazeOriginalEboot([string]$Disc) {
    $eboot = Join-Path $Disc 'PS3_GAME/USRDIR/EBOOT.BIN'
    return (Get-FileHash -LiteralPath $eboot -Algorithm SHA256).Hash -eq 'ba7f71740691b0b15829c0cab27a4a384a0128b32d1b759e00526e71a7850f34'
}
# One line for the logs identifying a non-original EBOOT.BIN: its size,
# SHA-256 and leading header bytes (SELF type and key revision, or ELF).
function Get-HazeEbootSummary([string]$Disc) {
    $eboot = Join-Path $Disc 'PS3_GAME/USRDIR/EBOOT.BIN'
    $stream = [IO.File]::OpenRead($eboot)
    try { $head = New-Object byte[] 32; $read = $stream.Read($head, 0, 32); $size = $stream.Length } finally { $stream.Dispose() }
    $hex = if ($read) { ($head[0..($read - 1)] | ForEach-Object { $_.ToString('x2') }) -join '' } else { 'empty' }
    $hash = (Get-FileHash -LiteralPath $eboot -Algorithm SHA256).Hash
    return "EBOOT.BIN: $size bytes, SHA-256 $hash, header $hex"
}
# An EBOOT.BIN that is already a plain ELF (some dumps ship it decrypted) needs
# no decryption: RPCS3 refuses it, so use it as EBOOT.ELF directly. Returns
# $true if it did.
function Copy-HazeDecryptedEboot([string]$Disc) {
    $eboot = Join-Path $Disc 'PS3_GAME/USRDIR/EBOOT.BIN'
    $stream = [IO.File]::OpenRead($eboot)
    try { $magic = New-Object byte[] 4; $read = $stream.Read($magic, 0, 4) } finally { $stream.Dispose() }
    if ($read -ne 4 -or $magic[0] -ne 0x7F -or [Text.Encoding]::ASCII.GetString($magic, 1, 3) -ne 'ELF') { return $false }
    Copy-Item -LiteralPath $eboot -Destination (Join-Path $Disc 'PS3_GAME/USRDIR/EBOOT.ELF') -Force
    return $true
}
function Assert-HazeElf([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "RPCS3 could not decrypt this disc image's EBOOT.BIN, so it is neither the original nor a re-signed copy of it. Use an unmodified dump of the Haze USA disc (BLUS30094); the README lists the tested image's SHA-256. Details are in setup.log and decrypt.*.log."
    }
    $hash = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    if ($hash -ne '07d6dfb04310d0a9fd0d2be554573c28dbf990499b1eb22e5c964e6d762a07bb') {
        throw "The disc's game executable is not the supported one (decrypted SHA-256 $hash). Use an unmodified Haze USA disc image (BLUS30094) without game updates or patches."
    }
}
# Windows paths (without long-path support) stop at 259 characters. The
# deepest prepared file is the disc's
# setup-<32 hex>\disc\PS3_GAME\USRDIR\pak\cell\sound_spanish.pak.00 under the
# data folder, 90 characters including the separator. Refuse a data folder
# that would push it past the limit before downloading anything.
$HazeDeepestDataFile = 90
function Assert-HazeDataPathLength([string]$Data) {
    $length = $Data.TrimEnd('\').Length + $HazeDeepestDataFile
    if ($length -gt 259) {
        throw "The install folder's path is too long for Windows: game files would need paths of $length characters, more than the 259 allowed. Choose a shorter install folder, for example C:\Games\Haze Recomp."
    }
}
# RPCS3's working copy goes in %LOCALAPPDATA%\Haze Recomp\work\hz-<8 hex>.
# Work folders left by an interrupted setup are removed after 12 hours.
function New-HazeSetupWork {
    $local = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { [Environment]::GetFolderPath('LocalApplicationData') }
    $base = Join-Path $local 'Haze Recomp\work'
    New-Item -ItemType Directory -Path $base -Force | Out-Null
    foreach ($folder in Get-ChildItem -LiteralPath $base -Directory -Force) {
        if ($folder.Name -notmatch '^hz-[0-9a-f]{8}$') { continue }
        if ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        if ($folder.LastWriteTimeUtc -gt [DateTime]::UtcNow.AddHours(-12)) { continue }
        try { Remove-Item -LiteralPath $folder.FullName -Recurse -Force } catch { }
    }
    $work = Join-Path $base ('hz-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory -Path $work | Out-Null
    return $work
}
# Keep RPCS3's log with the attempt's other logs, then delete the work folder.
function Close-HazeSetupWork([string]$Work, [string]$Attempt) {
    if (-not $Work -or -not (Test-Path -LiteralPath $Work -PathType Container)) { return }
    $log = Join-Path $Work 'rpcs3\portable\log\RPCS3.log'
    if ($Attempt -and (Test-Path -LiteralPath $Attempt -PathType Container) -and (Test-Path -LiteralPath $log -PathType Leaf)) {
        Copy-Item -LiteralPath $log -Destination (Join-Path $Attempt 'RPCS3.log') -Force
    }
    if ((Get-Item -LiteralPath $Work -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { return }
    Remove-Item -LiteralPath $Work -Recurse -Force
}
# Setup attempts live in setup-<32 hex digits> folders directly under the
# data folder. Remove every one except those listed. Folders are matched by
# name, not full path, so short (8.3) and long spellings of the same folder
# agree; links are skipped so nothing outside the data folder is reached.
# Returns the number removed.
function Remove-HazeSetupAttempts([string]$Data, [string[]]$Keep = @()) {
    if (-not (Test-Path -LiteralPath $Data -PathType Container)) { return 0 }
    $kept = @($Keep | Where-Object { $_ } | ForEach-Object { Split-Path -Leaf $_.TrimEnd('\') })
    $removed = 0
    foreach ($folder in Get-ChildItem -LiteralPath $Data -Directory -Force) {
        if ($folder.Name -notmatch '^setup-[0-9a-f]{32}$') { continue }
        if ($kept -contains $folder.Name) { continue }
        if ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        Remove-Item -LiteralPath $folder.FullName -Recurse -Force
        $removed++
    }
    return $removed
}
# The data folder's setup-<id> folder that launcher.ini's prepared disc lives
# in (as Join-Path $Data <id>), or $null.
function Get-HazeConfiguredAttempt([string]$Config, [string]$Data) {
    if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) { return $null }
    $line = Get-Content -LiteralPath $Config | Where-Object { $_ -match '^\s*DiscDirectory\s*=' } | Select-Object -First 1
    if (-not $line) { return $null }
    $disc = ($line -split '=', 2)[1].Trim().TrimEnd('\')
    if (-not $disc) { return $null }
    $name = Split-Path -Leaf (Split-Path -Parent $disc)
    if ($name -notmatch '^setup-[0-9a-f]{32}$') { return $null }
    $attempt = Join-Path $Data $name
    if (Test-Path -LiteralPath $attempt -PathType Container) { return $attempt }
    return $null
}
# Keep a failed attempt's own logs (small text files) for the installer log
# folder; the prepared disc, RPCS3 and firmware are deleted with the attempt.
function Save-HazeSetupLogs([string]$Attempt, [string]$Destination) {
    if (-not $Destination -or -not (Test-Path -LiteralPath $Attempt -PathType Container)) { return }
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    $logs = @(Get-ChildItem -LiteralPath $Attempt -File -Force | Where-Object { $_.Extension -in '.log','.txt' })
    $rpcs3 = Join-Path $Attempt 'rpcs3/portable/log/RPCS3.log'
    if (Test-Path -LiteralPath $rpcs3 -PathType Leaf) { $logs += Get-Item -LiteralPath $rpcs3 -Force }
    foreach ($log in $logs) {
        if ($log.Length -le 16MB) { Copy-Item -LiteralPath $log.FullName -Destination (Join-Path $Destination ('setup-' + $log.Name)) -Force }
    }
}
function Invoke-HazeHelper([string]$Exe, [string[]]$Arguments, [string]$WorkingDirectory, [string]$Log, [int]$TimeoutSeconds = 600, [int[]]$AllowedExitCodes = @(0)) {
    $Log = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Log)
    $WorkingDirectory = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($WorkingDirectory)
    # Windows paths cannot contain quotes. Quote every argument, including spaces.
    $quoted = foreach ($arg in $Arguments) {
        if ($arg.Contains('"') -or $arg.EndsWith('\')) { throw 'Unsupported helper argument.' }
        '"' + $arg + '"'
    }
    $info = New-Object Diagnostics.ProcessStartInfo $Exe, ($quoted -join ' ')
    $info.WorkingDirectory = $WorkingDirectory
    $info.UseShellExecute = $false; $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true; $info.RedirectStandardError = $true
    $process = [Diagnostics.Process]::Start($info)
    try {
        # Read both streams concurrently so neither pipe fills and blocks the helper.
        $stdout = $process.StandardOutput.ReadToEndAsync(); $stderr = $process.StandardError.ReadToEndAsync()
        $timedOut = -not $process.WaitForExit($TimeoutSeconds*1000)
        if ($timedOut) { $process.Kill() }
        $process.WaitForExit()
        [IO.File]::WriteAllText("$Log.stdout.log", $stdout.Result)
        [IO.File]::WriteAllText("$Log.stderr.log", $stderr.Result)
        if ($timedOut) { throw "Setup helper timed out. See $Log.*.log" }
        [IO.File]::WriteAllText("$Log.exit-code.txt", [string]$process.ExitCode)
        if ($AllowedExitCodes -notcontains $process.ExitCode) { throw "Setup helper failed ($($process.ExitCode)). See $Log.*.log" }
    } finally { $process.Dispose() }
}
