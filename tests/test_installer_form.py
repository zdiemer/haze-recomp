"""Build the installer form without its payload and check the keep-existing option.

"Keep my existing prepared game and firmware" must follow the chosen install
location: unticked and greyed for a folder without an installation, ticked
by default for one with launcher.ini.
"""
from pathlib import Path
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HARNESS = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
static class Harness {
    static T Field<T>(object form, string name) {
        return (T)typeof(Installer).GetField(name, BindingFlags.Instance | BindingFlags.NonPublic).GetValue(form);
    }
    static void Expect(bool condition, string message) { if (!condition) throw new Exception(message); }
    [STAThread]
    static int Main(string[] args) {
        try {
            string fresh = args[0], existing = args[1];
            var form = (Form)Activator.CreateInstance(typeof(Installer), true);
            var destination = Field<TextBox>(form, "destination");
            var reuse = Field<CheckBox>(form, "reuse");
            var discKey = Field<TextBox>(form, "discKey");
            destination.Text = fresh;
            Expect(!reuse.Enabled && !reuse.Checked, "fresh folder: option must be unticked and greyed");
            Expect(discKey.Enabled, "fresh folder: the disc key box must be available");
            destination.Text = existing;
            Expect(reuse.Enabled && reuse.Checked, "existing install: option must be available and ticked");
            Expect(!discKey.Enabled, "keeping the prepared game: the disc key box must be greyed");
            reuse.Checked = false;
            destination.Text = existing + "\\";
            Expect(reuse.Enabled && !reuse.Checked, "same install: the user's choice must stay");
            destination.Text = fresh;
            Expect(!reuse.Enabled && !reuse.Checked, "back to a fresh folder: unticked and greyed again");
            destination.Text = "C:\\bad|path";
            Expect(!reuse.Enabled && !reuse.Checked, "invalid path: unticked and greyed");
            // Install folder length limit (setup's deepest file must stay within 259).
            Expect(Installer.MaxInstallPath == 153, "install path limit changed: " + Installer.MaxInstallPath);
            Expect(!Installer.TooLong("C:\\" + new string('a', 150)), "153-character folder must be accepted");
            Expect(Installer.TooLong("C:\\" + new string('a', 151)), "154-character folder must be refused");
            Expect(!Installer.TooLong("C:\\" + new string('a', 150) + "\\"), "a trailing separator must not count");
            // Disc key: optional, 32 hex digits, spaces ignored.
            Expect(Installer.NormalizeDiscKey(" ") == "", "an empty disc key means none");
            Expect(Installer.NormalizeDiscKey("00112233 44556677 8899aabb ccddeeff") == "00112233445566778899AABBCCDDEEFF", "disc key not normalized");
            foreach (string bad in new[] { "0011", "zz112233445566778899aabbccddeeff", "00112233445566778899aabbccddeeff00" }) {
                bool refused = false;
                try { Installer.NormalizeDiscKey(bad); } catch { refused = true; }
                Expect(refused, "malformed disc key accepted: " + bad);
            }
            // A failed first installation leaves nothing behind.
            string created = Path.Combine(args[2], "created"), kept = Path.Combine(args[2], "kept");
            Directory.CreateDirectory(Path.Combine(created, "config"));
            File.WriteAllText(Path.Combine(created, "config", "a.ini"), "x");
            Installer.RemoveLeftovers(created, new string[0], true);
            Expect(!Directory.Exists(created), "a folder created by the failed installation must be removed");
            Directory.CreateDirectory(Path.Combine(kept, "config"));
            Directory.CreateDirectory(Path.Combine(kept, "local", "user-data"));
            File.WriteAllText(Path.Combine(kept, "config", "a.ini"), "x");
            File.WriteAllText(Path.Combine(kept, "notes.txt"), "the user's");
            Installer.RemoveLeftovers(kept, new List<string> { Path.Combine(kept, "config", "a.ini") }, false);
            Expect(File.Exists(Path.Combine(kept, "notes.txt")), "a file the installer did not add was removed");
            Expect(!Directory.Exists(Path.Combine(kept, "config")) && !Directory.Exists(Path.Combine(kept, "local")),
                "empty folders the installer added must be removed");
            Console.WriteLine("ok");
            return 0;
        } catch (Exception e) { Console.Error.WriteLine(e.InnerException != null ? e.InnerException.ToString() : e.ToString()); return 1; }
    }
}
'''

with tempfile.TemporaryDirectory(prefix='haze installer form ') as directory:
    work = Path(directory)
    fresh = work / 'fresh install'
    existing = work / 'existing install'
    fresh.mkdir()
    existing.mkdir()
    leftovers = work / 'leftovers'
    leftovers.mkdir()
    (existing / 'launcher.ini').write_text('[Launcher]\n')
    (work / 'Harness.cs').write_text(HARNESS)
    compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    exe = work / 'form.exe'
    subprocess.run([str(compiler), '/nologo', '/target:exe', '/platform:x64', '/main:Harness',
                    '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll',
                    '/reference:System.IO.Compression.dll', '/reference:System.IO.Compression.FileSystem.dll',
                    f'/out:{exe}', str(ROOT / 'installer/Program.cs'), str(work / 'Harness.cs')], check=True)
    result = subprocess.run([str(exe), str(fresh), str(existing), str(leftovers)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
print('Installer keep-existing option follows the chosen location: fresh, existing, user choice, invalid path; install path length limit enforced; disc key validated; failed first install leaves nothing.')
