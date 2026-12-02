using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Win32;

class Setup {
    [STAThread]
    static int Main() {
        if (MessageBox.Show("Install Folio History for this Windows account?", "Folio History Setup",
                MessageBoxButtons.OKCancel) != DialogResult.OK) return 0;
        try {
            var root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                    "Programs", "FolioHistory");
            var folder = Path.Combine(root, "app-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(folder);
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload"))
            using (var zip = new ZipArchive(stream)) {
                zip.ExtractToDirectory(folder);
            }
            var exe = Path.Combine(folder, "FolioHistory.exe");
            var uninstall = Path.Combine(root, "Uninstall.ps1");
            using (var script = Assembly.GetExecutingAssembly().GetManifestResourceStream("uninstall"))
            using (var output = File.Create(uninstall)) {
                script.CopyTo(output);
            }
            var powershell = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
            using (var entry = Registry.CurrentUser.CreateSubKey(
                    @"Software\Microsoft\Windows\CurrentVersion\Uninstall\FolioHistory")) {
                entry.SetValue("DisplayName", "Folio History");
                entry.SetValue("DisplayIcon", exe);
                entry.SetValue("InstallLocation", root);
                entry.SetValue("UninstallString", "\"" + powershell +
                    "\" -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File \"" + uninstall + "\"");
                entry.SetValue("NoModify", 1);
                entry.SetValue("NoRepair", 1);
            }
            dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
            dynamic link = shell.CreateShortcut(Path.Combine(Environment.GetFolderPath(
                Environment.SpecialFolder.Programs), "Folio History.lnk"));
            link.TargetPath = exe;
            link.WorkingDirectory = folder;
            link.Save();
            using (var protocol = Registry.CurrentUser.CreateSubKey(@"Software\Classes\foliohistory")) {
                protocol.SetValue("", "URL:Folio History");
                protocol.SetValue("URL Protocol", "");
                using (var command = protocol.CreateSubKey(@"shell\open\command"))
                    command.SetValue("", "\"" + exe + "\" \"%1\"");
            }
            MessageBox.Show("Open Folio History from the Start menu.", "Installation complete");
            return 0;
        } catch (Exception error) {
            MessageBox.Show(error.Message, "Folio History setup failed");
            return 1;
        }
    }
}
