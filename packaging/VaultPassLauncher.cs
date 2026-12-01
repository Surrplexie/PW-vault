using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

// Single-file stub. The PyInstaller runtime is appended after this exe.
// First launch unpacks it under %LOCALAPPDATA%\VaultPass\runtime\<id>.
// Later launches skip the unpack and start the cached exe.
internal static class VaultPassLauncher
{
    const string Magic = "VLTPS001";
    const int FooterLen = 32;

    [DllImport("user32.dll")]
    static extern bool AllowSetForegroundWindow(int dwProcessId);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    [STAThread]
    static int Main()
    {
        try
        {
            string self = Process.GetCurrentProcess().MainModule.FileName;
            string home = Path.GetDirectoryName(self);
            Footer foot = ReadFooter(self);
            string cache = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "VaultPass", "runtime", foot.BuildId);
            string exe = Path.Combine(cache, "VaultPass.exe");
            if (!File.Exists(exe) || !File.Exists(Path.Combine(cache, ".ready")))
                ExtractWithWindow(self, foot, cache);
            Launch(exe, home);
            return 0;
        }
        catch (Exception ex)
        {
            MessageBoxW(IntPtr.Zero, ex.Message, "VaultPass", 0x10);
            return 1;
        }
    }

    static void ExtractWithWindow(string self, Footer foot, string cache)
    {
        Application.EnableVisualStyles();
        var form = new Form();
        form.Text = "VaultPass";
        form.FormBorderStyle = FormBorderStyle.FixedDialog;
        form.StartPosition = FormStartPosition.CenterScreen;
        form.MaximizeBox = false;
        form.MinimizeBox = false;
        form.ControlBox = false;
        form.TopMost = true;
        form.ClientSize = new System.Drawing.Size(420, 110);
        form.Controls.Add(new Label
        {
            Text = "Preparing VaultPass.\r\nThis happens once per version.",
            Dock = DockStyle.Fill,
            TextAlign = System.Drawing.ContentAlignment.MiddleCenter,
            Font = new System.Drawing.Font("Segoe UI", 11f),
        });
        form.Shown += delegate
        {
            try
            {
                using (var mutex = new Mutex(false, @"Local\VaultPassRuntime"))
                {
                    bool owned = false;
                    try
                    {
                        try { mutex.WaitOne(); }
                        catch (AbandonedMutexException) { }
                        owned = true;
                        string exe = Path.Combine(cache, "VaultPass.exe");
                        if (!File.Exists(exe) || !File.Exists(Path.Combine(cache, ".ready")))
                            Extract(self, foot, cache);
                    }
                    finally
                    {
                        if (owned)
                            mutex.ReleaseMutex();
                    }
                }
            }
            catch (Exception ex)
            {
                MessageBoxW(IntPtr.Zero, ex.Message, "VaultPass", 0x10);
                Environment.Exit(1);
            }
            form.Close();
        };
        Application.Run(form);
    }

    static void Extract(string self, Footer foot, string cache)
    {
        string parent = Path.GetDirectoryName(cache);
        Directory.CreateDirectory(parent);
        string partial = cache + ".partial";
        string tmpZip = Path.Combine(parent, foot.BuildId + ".zip");
        DeleteDir(partial);
        try
        {
            using (var src = new FileStream(self, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            using (var dst = new FileStream(tmpZip, FileMode.Create, FileAccess.Write, FileShare.None))
            {
                src.Seek(foot.ZipStart, SeekOrigin.Begin);
                byte[] buf = new byte[1024 * 1024];
                long left = foot.ZipLength;
                while (left > 0)
                {
                    int n = src.Read(buf, 0, (int)Math.Min(buf.Length, left));
                    if (n <= 0)
                        throw new EndOfStreamException("VaultPass payload is truncated.");
                    dst.Write(buf, 0, n);
                    left -= n;
                }
            }
            ZipFile.ExtractToDirectory(tmpZip, partial);
            File.WriteAllText(Path.Combine(partial, ".ready"), foot.BuildId, Encoding.ASCII);
            if (!File.Exists(Path.Combine(partial, "VaultPass.exe")))
                throw new InvalidDataException("Unpacked runtime is missing VaultPass.exe.");
            DeleteDir(cache);
            MoveDir(partial, cache);
        }
        finally
        {
            try { if (File.Exists(tmpZip)) File.Delete(tmpZip); } catch { }
            DeleteDir(partial);
        }
    }

    static void MoveDir(string src, string dst)
    {
        for (int i = 0; i < 8; i++)
        {
            try
            {
                Directory.Move(src, dst);
                return;
            }
            catch (IOException)
            {
                Thread.Sleep(100 * (i + 1));
            }
        }
        Directory.Move(src, dst);
    }

    static void DeleteDir(string path)
    {
        if (!Directory.Exists(path))
            return;
        for (int i = 0; i < 8; i++)
        {
            try
            {
                Directory.Delete(path, true);
                return;
            }
            catch (IOException)
            {
                Thread.Sleep(100 * (i + 1));
            }
        }
        try { Directory.Delete(path, true); } catch { }
    }

    static void Launch(string exe, string home)
    {
        if (!File.Exists(exe))
            throw new FileNotFoundException("Cached VaultPass runtime is missing.", exe);
        AllowSetForegroundWindow(-1);
        var psi = new ProcessStartInfo();
        psi.FileName = exe;
        psi.WorkingDirectory = home;
        psi.UseShellExecute = false;
        psi.EnvironmentVariables["VAULTPASS_HOME"] = home;
        Process.Start(psi);
    }

    static Footer ReadFooter(string self)
    {
        byte[] foot = new byte[FooterLen];
        long length;
        using (var fs = new FileStream(self, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
        {
            length = fs.Length;
            if (length < FooterLen + 22)
                throw new InvalidDataException("This VaultPass.exe has no embedded runtime.");
            fs.Seek(-FooterLen, SeekOrigin.End);
            int got = 0;
            while (got < FooterLen)
            {
                int n = fs.Read(foot, got, FooterLen - got);
                if (n <= 0)
                    throw new EndOfStreamException("Could not read VaultPass footer.");
                got += n;
            }
        }
        string magic = Encoding.ASCII.GetString(foot, 0, 8);
        if (magic != Magic)
            throw new InvalidDataException("This VaultPass.exe has no embedded runtime.");
        long zipLen = BitConverter.ToInt64(foot, 8);
        string buildId = Encoding.ASCII.GetString(foot, 16, 16);
        if (zipLen < 22 || zipLen > length - FooterLen)
            throw new InvalidDataException("VaultPass payload size is invalid.");
        for (int i = 0; i < buildId.Length; i++)
        {
            char c = buildId[i];
            bool hex = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
            if (!hex)
                throw new InvalidDataException("VaultPass build id is invalid.");
        }
        return new Footer(length - FooterLen - zipLen, zipLen, buildId);
    }

    struct Footer
    {
        public readonly long ZipStart;
        public readonly long ZipLength;
        public readonly string BuildId;
        public Footer(long zipStart, long zipLength, string buildId)
        {
            ZipStart = zipStart;
            ZipLength = zipLength;
            BuildId = buildId;
        }
    }
}
