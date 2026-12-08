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
# Redump dumps (most PS3 ISOs) keep the disc's encryption. Sector 0 lists the
# unencrypted sector ranges as inclusive [first, last] pairs; every sector
# between one range and the next is AES-128-CBC encrypted with the disc key,
# IV = sector number (big-endian). The directories are unencrypted, so 7-Zip
# extracts the files, but as encrypted bytes. HazeDisc rewrites PS3_GAME from
# the image, decrypting those sectors. The key is the user's: Redump publishes
# it per dump; setup never ships one.
$HazeRedumpPage = 'http://redump.org/disc/11754/'
function Initialize-HazeDisc {
    if ('HazeDisc' -as [type]) { return }
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;

public static class HazeDisc
{
    public const int Sector = 2048;
    const string Eboot = "PS3_GAME\\USRDIR\\EBOOT.BIN";

    static uint BE(byte[] b, int o) { return (uint)(b[o] << 24 | b[o + 1] << 16 | b[o + 2] << 8 | b[o + 3]); }
    static uint LE(byte[] b, int o) { return (uint)(b[o] | b[o + 1] << 8 | b[o + 2] << 16 | b[o + 3] << 24); }

    static void ReadAt(FileStream f, long offset, byte[] buffer, int count)
    {
        f.Position = offset;
        for (int done = 0; done < count; ) {
            int n = f.Read(buffer, done, count - done);
            if (n <= 0) throw new EndOfStreamException("The disc image is truncated.");
            done += n;
        }
    }

    // Unencrypted [first, last] sector pairs, or null without a PS3 region table.
    static uint[] PlainRanges(FileStream f)
    {
        var s = new byte[Sector];
        ReadAt(f, 0, s, Sector);
        uint count = BE(s, 0);
        if (count == 0 || count > 64) return null;
        var ranges = new uint[count * 2];
        for (int i = 0; i < ranges.Length; i++) {
            ranges[i] = BE(s, 8 + 4 * i);
            if (i > 0 && ranges[i] < ranges[i - 1]) return null;
        }
        return ranges;
    }

    static bool IsEncrypted(uint[] plain, long sector)
    {
        if (plain == null) return false;
        for (int i = 1; i + 1 < plain.Length; i += 2)
            if (sector > plain[i] && sector < plain[i + 1]) return true;
        return false;
    }

    // Relative path (backslashes) -> extents {sector, bytes}, from the Joliet
    // tree when present (the names 7-Zip extracts), else the ISO 9660 tree.
    // Files over 4 GB have several extents.
    static Dictionary<string, List<long[]>> Files(FileStream f)
    {
        var descriptor = new byte[Sector];
        byte[] root = null;
        bool joliet = false;
        for (int s = 16; s < 64; s++) {
            ReadAt(f, (long)s * Sector, descriptor, Sector);
            if (Encoding.ASCII.GetString(descriptor, 1, 5) != "CD001" || descriptor[0] == 255) break;
            bool isJoliet = descriptor[0] == 2 && descriptor[88] == 0x25 && descriptor[89] == 0x2F &&
                (descriptor[90] == 0x40 || descriptor[90] == 0x43 || descriptor[90] == 0x45);
            if ((descriptor[0] == 1 && root == null) || isJoliet) {
                root = new byte[34];
                Array.Copy(descriptor, 156, root, 0, 34);
                joliet = isJoliet;
                if (isJoliet) break;
            }
        }
        if (root == null) throw new InvalidDataException("The disc image has no ISO 9660 file system.");
        var files = new Dictionary<string, List<long[]>>(StringComparer.OrdinalIgnoreCase);
        Walk(f, LE(root, 2), LE(root, 10), "", joliet, files, 0);
        return files;
    }

    static void Walk(FileStream f, uint extent, uint length, string prefix, bool joliet,
        Dictionary<string, List<long[]>> files, int depth)
    {
        if (depth > 16 || length > (16u << 20)) throw new InvalidDataException("Corrupt folder in the disc image.");
        var data = new byte[(length + Sector - 1) / Sector * Sector];
        ReadAt(f, (long)extent * Sector, data, data.Length);
        for (int o = 0; o < length; ) {
            int size = data[o];
            if (size == 0) { o = (o / Sector + 1) * Sector; continue; }
            if (size < 34 || o + size > data.Length || 33 + data[o + 32] > size)
                throw new InvalidDataException("Corrupt folder in the disc image.");
            int nameLength = data[o + 32];
            bool self = nameLength == 1 && (data[o + 33] == 0 || data[o + 33] == 1);
            if (!self) {
                string name = joliet ? Encoding.BigEndianUnicode.GetString(data, o + 33, nameLength)
                                     : Encoding.ASCII.GetString(data, o + 33, nameLength);
                int version = name.IndexOf(';');
                if (version >= 0) name = name.Substring(0, version);
                if (!joliet) name = name.TrimEnd('.');
                string path = prefix + name;
                if ((data[o + 25] & 2) != 0) Walk(f, LE(data, o + 2), LE(data, o + 10), path + "\\", joliet, files, depth + 1);
                else {
                    List<long[]> extents;
                    if (!files.TryGetValue(path, out extents)) files[path] = extents = new List<long[]>();
                    extents.Add(new long[] { LE(data, o + 2), LE(data, o + 10) });
                }
            }
            o += size;
        }
    }

    // Decrypts whole sectors: ECB, then XOR each block with the previous
    // ciphertext block, the first with the IV (the sector number).
    static void DecryptSectors(ICryptoTransform ecb, uint[] plain, long first, int count, byte[] input, byte[] output)
    {
        int bytes = count * Sector;
        if (ecb.TransformBlock(input, 0, bytes, output, 0) != bytes) throw new CryptographicException("AES transform failed.");
        for (int s = 0; s < count; s++) {
            long sector = first + s;
            int b = s * Sector;
            if (!IsEncrypted(plain, sector)) { Buffer.BlockCopy(input, b, output, b, Sector); continue; }
            for (int i = 15, shift = 0; i >= 8; i--, shift += 8) output[b + i] ^= (byte)(sector >> shift);
            for (int i = 16; i < Sector; i++) output[b + i] ^= input[b + i - 16];
        }
    }

    static ICryptoTransform Decryptor(byte[] key)
    {
        if (key == null || key.Length != 16) throw new ArgumentException("A disc key is 16 bytes.");
        var aes = Aes.Create();
        aes.Mode = CipherMode.ECB;
        aes.Padding = PaddingMode.None;
        aes.Key = key;
        return aes.CreateDecryptor();
    }

    // True if the image has a PS3 region table and EBOOT.BIN starts in an
    // encrypted sector.
    public static bool EbootEncrypted(string iso)
    {
        using (var f = new FileStream(iso, FileMode.Open, FileAccess.Read, FileShare.Read)) {
            var plain = PlainRanges(f);
            List<long[]> eboot;
            return plain != null && Files(f).TryGetValue(Eboot, out eboot) && IsEncrypted(plain, eboot[0][0]);
        }
    }

    // A key is right if EBOOT.BIN's first sector decrypts to a SELF header.
    public static bool KeyMatches(string iso, byte[] key)
    {
        using (var f = new FileStream(iso, FileMode.Open, FileAccess.Read, FileShare.Read))
        using (var ecb = Decryptor(key)) {
            var plain = PlainRanges(f);
            List<long[]> eboot;
            if (plain == null || !Files(f).TryGetValue(Eboot, out eboot)) return false;
            var input = new byte[Sector];
            var output = new byte[Sector];
            ReadAt(f, eboot[0][0] * Sector, input, Sector);
            DecryptSectors(ecb, plain, eboot[0][0], 1, input, output);
            return output[0] == (byte)'S' && output[1] == (byte)'C' && output[2] == (byte)'E' && output[3] == 0;
        }
    }

    // Rewrites every PS3_GAME file under disc from the image, decrypted.
    // Returns "relative path|bytes|SHA-256" per file.
    public static string[] Extract(string iso, string disc, byte[] key)
    {
        var results = new List<string>();
        using (var f = new FileStream(iso, FileMode.Open, FileAccess.Read, FileShare.Read, 1 << 16))
        using (var ecb = Decryptor(key)) {
            var plain = PlainRanges(f);
            if (plain == null) throw new InvalidDataException("The disc image has no PS3 region table.");
            const int Chunk = 512;
            var input = new byte[Chunk * Sector];
            var output = new byte[Chunk * Sector];
            foreach (var entry in Files(f)) {
                if (!entry.Key.StartsWith("PS3_GAME\\", StringComparison.OrdinalIgnoreCase)) continue;
                string target = Path.Combine(disc, entry.Key);
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                long written = 0;
                using (var sha = SHA256.Create())
                using (var o = new FileStream(target, FileMode.Create, FileAccess.Write, FileShare.None, 1 << 16)) {
                    foreach (var extent in entry.Value) {
                        long sector = extent[0], remaining = extent[1];
                        while (remaining > 0) {
                            int count = (int)Math.Min(Chunk, (remaining + Sector - 1) / Sector);
                            ReadAt(f, sector * Sector, input, count * Sector);
                            DecryptSectors(ecb, plain, sector, count, input, output);
                            int bytes = (int)Math.Min(remaining, (long)count * Sector);
                            o.Write(output, 0, bytes);
                            sha.TransformBlock(output, 0, bytes, null, 0);
                            written += bytes;
                            remaining -= bytes;
                            sector += count;
                        }
                    }
                    sha.TransformFinalBlock(new byte[0], 0, 0);
                    results.Add(entry.Key + "|" + written + "|" + BitConverter.ToString(sha.Hash).Replace("-", ""));
                }
            }
        }
        return results.ToArray();
    }
}
'@
}
# The supported disc's PS3_GAME files after decryption (Redump BLUS30094 01.02).
$HazeDiscFiles = @{
    'PS3_GAME\ICON0.PNG' = 'cec71eba5b2866ec7b15cfb5ebe2428e50ba3b48d3f41a790c829c351b076697'
    'PS3_GAME\ICON1.PAM' = '1f14d489068de5332a855bb8230166474e15ee1e31100f9d321078e96300d8bf'
    'PS3_GAME\PARAM.SFO' = '6f29adcbe25835e09752da894ad898fa0fd96fa63b697142ac240550eca371b4'
    'PS3_GAME\PIC0.PNG' = '9030736a594cfb5c66650b73638b2381359ac40b57fa3857e8b5638dabd4cb12'
    'PS3_GAME\PIC1.PNG' = 'be7acb401362d11170af8919e383bcd23bc4a0b31320a9a615b8edf87f2a3204'
    'PS3_GAME\PIC2.PNG' = 'e5b6076a712ef92a46e6e89d90cb75c9d9e4497aa6a3b8b0c576a1bb105901a0'
    'PS3_GAME\PS3LOGO.DAT' = 'e08430957ac3f4ee719dc2ed04d3443c395dd3b997d8f34f68a1b5c37d92f425'
    'PS3_GAME\SND0.AT3' = '5cc325dee92873588f827683144e714fcefc835060859d4b4b4862e5c79741e8'
    'PS3_GAME\USRDIR\assets\g5\pamf\attract.pam' = '8fd655f0d8c82f37abe4af3437bebb1577ad3e84bc2b6dc4d73aceb9deb94162'
    'PS3_GAME\USRDIR\assets\g5\pamf\frd.pam' = '9f2bff86ccb26d2ac3016b3ca81b5902fefe18c3aa158ccea9de1d662d7167ca'
    'PS3_GAME\USRDIR\assets\g5\pamf\frd43.pam' = 'b2135748db1aa73b35da658cb2bd43b069f448dd51e97bdee58516edbbd20ff4'
    'PS3_GAME\USRDIR\assets\g5\pamf\ubi.pam' = 'e5c672a2147985ac90fcd8ba22440d1defc8af259a9553814fc0e8f37147a44e'
    'PS3_GAME\USRDIR\assets\g5\pamf\ubi43.pam' = '193db062f76f701c63c8e3ac99f105270299c52b739864e719075aad91d6bb4a'
    'PS3_GAME\USRDIR\EBOOT.BIN' = 'ba7f71740691b0b15829c0cab27a4a384a0128b32d1b759e00526e71a7850f34'
    'PS3_GAME\USRDIR\pak\cell\71423f03.pak' = 'aa85ffcd2415dc959248f3258f2a4ff5eb6c7afb5cb3785de31bc07999d2630c'
    'PS3_GAME\USRDIR\pak\cell\71423f03.pak.00' = '5c889556c22171a286cb08ed46cee7c30028aa9e6c85e3229ac3c53d84ce22bc'
    'PS3_GAME\USRDIR\pak\cell\install.qik' = '4496a776ac948a85f6cca3597630e6b43d49a4e2d5de8f151095c3ee9d89749e'
    'PS3_GAME\USRDIR\pak\cell\install.val' = 'bdcea6ad1adadd29835c33e179ff369e73f707d6420d011e4044d673652bbd6b'
    'PS3_GAME\USRDIR\pak\cell\misc.pak' = '6559d88515e8ef3b6ce33da61d8566f087303130e43a00ded8b6556e88d78c4d'
    'PS3_GAME\USRDIR\pak\cell\misc.pak.00' = 'e7a43ea9f7eb9d718dfff962938c0104d42ae06581f09e964e497742471dfb66'
    'PS3_GAME\USRDIR\pak\cell\sound_english.pak' = '7a81cc4f13d1eef99329eb00a9a5b911e38385393672dd547ba0925be29ea1fe'
    'PS3_GAME\USRDIR\pak\cell\sound_english.pak.00' = 'cff469442ca8f1115ab339a6bc2ae5388b6395849d767a0cb34bf1eeda257fda'
    'PS3_GAME\USRDIR\pak\cell\sound_english.pak.01' = '4824bcbe4cbb9c5ca7db701b0e07014727fcfba263bc929f6cb4e3a79911d786'
    'PS3_GAME\USRDIR\pak\cell\sound_french.pak' = 'bc56d345138fd41ec50810c70796e148b5a792a2fe42a045d9561eceb03593d7'
    'PS3_GAME\USRDIR\pak\cell\sound_french.pak.00' = '604139f123018da264d03a9919c20863f898caefc54017ba34d8ca6f6eaa2d7d'
    'PS3_GAME\USRDIR\pak\cell\sound_spanish.pak' = '468d82423087dacb48341c3d535155329abb9848422b4abe6eabdf0ba32581ee'
    'PS3_GAME\USRDIR\pak\cell\sound_spanish.pak.00' = 'ae12615f00a6f1e588037bbd7ee4583655079b2b2378e44fe5d152b9acdf076e'
}
# True if extraction produced an EBOOT.BIN that is neither a SELF nor an ELF
# and the image says it sits in an encrypted region.
function Test-HazeEncryptedDisc([string]$Iso, [string]$Disc) {
    $eboot = Join-Path $Disc 'PS3_GAME/USRDIR/EBOOT.BIN'
    $stream = [IO.File]::OpenRead($eboot)
    try { $magic = New-Object byte[] 4; $read = $stream.Read($magic, 0, 4) } finally { $stream.Dispose() }
    $text = if ($read -eq 4) { [Text.Encoding]::ASCII.GetString($magic) } else { '' }
    if ($text -eq "SCE$([char]0)" -or $text -eq "$([char]0x7F)ELF") { return $false }
    Initialize-HazeDisc
    return [HazeDisc]::EbootEncrypted($Iso)
}
# A key is 32 hex digits (a .dkey, or pasted) or a 16-byte binary .key file
# (Redump's download). Returns $null if the text or file is neither.
function ConvertTo-HazeDiscKey([string]$Value) {
    if (-not $Value) { return $null }
    $hex = $Value -replace '\s', ''
    if ($hex -match '^[0-9A-Fa-f]{32}$') {
        # The leading comma keeps PowerShell from unrolling the array.
        return ,[byte[]](0..15 | ForEach-Object { [Convert]::ToByte($hex.Substring($_ * 2, 2), 16) })
    }
    if (-not (Test-Path -LiteralPath $Value -PathType Leaf)) { return $null }
    $item = Get-Item -LiteralPath $Value
    if ($item.Length -eq 16) { return ,[IO.File]::ReadAllBytes($item.FullName) }
    if ($item.Length -gt 128) { return $null }
    $hex = ([IO.File]::ReadAllText($item.FullName)) -replace '\s', ''
    if ($hex -match '^[0-9A-Fa-f]{32}$') { return ,(ConvertTo-HazeDiscKey $hex) }
    return $null
}
# Redump serves each dump's disc key (16 bytes) only over HTTP. Nothing trusts
# the download: the key must decrypt EBOOT.BIN, and every decrypted file must
# match its SHA-256, so a wrong or tampered key can only fail.
$HazeRedumpKeyUrl = 'http://redump.org/disc/11754/key/'
function Get-HazeRedumpKey([string]$Url) {
    $request = [Net.WebRequest]::Create($Url)
    $request.Timeout = 30000
    $response = $request.GetResponse()
    try {
        $stream = $response.GetResponseStream()
        $buffer = New-Object byte[] 257
        $read = 0
        while ($read -lt $buffer.Length) {
            $n = $stream.Read($buffer, $read, $buffer.Length - $read)
            if ($n -le 0) { break }
            $read += $n
        }
    } finally { $response.Close() }
    if ($read -eq 16) { return ,[byte[]]$buffer[0..15] }
    $hex = if ($read -le 256) { ([Text.Encoding]::ASCII.GetString($buffer, 0, $read)) -replace '\s', '' } else { '' }
    if ($hex -match '^[0-9A-Fa-f]{32}$') { return ,(ConvertTo-HazeDiscKey $hex) }
    throw 'the response was not a disc key'
}
# Tries the entered key, then key files next to the ISO (same name first),
# then Redump's published key for the supported dump. Returns the first key
# that decrypts the image's EBOOT.BIN.
function Select-HazeDiscKey([string]$Iso, [string]$DiscKey, [string]$KeyUrl = $HazeRedumpKeyUrl) {
    Initialize-HazeDisc
    $candidates = New-Object System.Collections.Generic.List[object]
    if ($DiscKey) {
        $key = ConvertTo-HazeDiscKey $DiscKey
        if (-not $key) { throw 'The disc key must be 32 hexadecimal characters, or a .key/.dkey file.' }
        $candidates.Add(@('the entered disc key', $key))
    }
    $folder = Split-Path -Parent $Iso
    $base = [IO.Path]::GetFileNameWithoutExtension($Iso)
    $files = @(Get-ChildItem -LiteralPath $folder -File -Force | Where-Object { $_.Extension -in '.key', '.dkey' } |
        Sort-Object @{ Expression = { $_.BaseName -ne $base } }, Name)
    foreach ($file in $files) {
        $key = ConvertTo-HazeDiscKey $file.FullName
        if ($key) { $candidates.Add(@($file.Name, $key)) }
    }
    foreach ($candidate in $candidates) {
        if ([HazeDisc]::KeyMatches($Iso, $candidate[1])) { return @{ Source = $candidate[0]; Key = $candidate[1] } }
    }
    # Write-Host: this function's output is its return value.
    Write-Host 'Downloading the disc key from redump.org...'
    $failure = $null
    try {
        $key = Get-HazeRedumpKey $KeyUrl
        if ([HazeDisc]::KeyMatches($Iso, $key)) { return @{ Source = 'redump.org'; Key = $key } }
        $candidates.Add(@('redump.org', $key))
    } catch {
        # The innermost exception holds the cause ("Unable to connect to the remote server").
        $exception = $_.Exception
        while ($exception.InnerException) { $exception = $exception.InnerException }
        $failure = $exception.Message.TrimEnd('.')
    }
    $manual = "Download the key from $HazeRedumpPage (the Key link, a file named like 'Haze (USA) (En,Fr,Es).key'), save it in the same folder as the ISO and run the installer again, or paste the 32-character key into the installer's Disc key box."
    if ($candidates.Count -eq 0) {
        throw "This disc image is encrypted, as Redump dumps are, and setup could not download its disc key from redump.org ($failure). $manual"
    }
    $tried = ($candidates | ForEach-Object { $_[0] }) -join ', '
    $note = if ($failure) { " Downloading Redump's key failed ($failure)." } else { '' }
    throw "The disc key does not match this disc image (tried: $tried).$note Use the key for Haze (USA) BLUS30094 from $HazeRedumpPage."
}
# Rewrites PS3_GAME from an encrypted image and checks every file against the
# supported disc. Returns the number of bytes written.
function Expand-HazeEncryptedDisc([string]$Iso, [string]$Disc, [byte[]]$Key, [hashtable]$Expected = $HazeDiscFiles) {
    Initialize-HazeDisc
    $written = @{}
    $total = [long]0
    foreach ($line in [HazeDisc]::Extract($Iso, $Disc, $Key)) {
        $path, $bytes, $hash = $line -split '\|'
        $written[$path] = $hash
        $total += [long]$bytes
    }
    foreach ($path in $Expected.Keys) {
        if (-not $written.ContainsKey($path)) { throw "The decrypted disc image has no $path. It is not the supported Haze USA disc (BLUS30094 01.02)." }
        if ($written[$path] -ne $Expected[$path]) { throw "After decryption, $path does not match the Haze USA disc (BLUS30094 01.02). The disc image or its key is not the supported Redump dump." }
    }
    return $total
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
