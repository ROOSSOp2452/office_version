using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using Microsoft.Win32;

class Uninstall {
    const string Title = "Uninstall Doc-Ver";

    // Only installer-owned version folders may be removed; never follow junctions.
    internal static string[] VersionFolders(string root) {
        var folders = new System.Collections.Generic.List<string>();
        if (!Directory.Exists(root)) return folders.ToArray();
        CheckDirectory(root);
        foreach (var folder in Directory.GetDirectories(root)) {
            if (!Regex.IsMatch(Path.GetFileName(folder), "^app-[0-9a-f]{32}$")) continue;
            CheckTree(folder);
            folders.Add(folder);
        }
        return folders.ToArray();
    }

    static void CheckDirectory(string path) {
        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Cannot uninstall through a linked directory: " + path);
    }

    static void CheckTree(string path) {
        CheckDirectory(path);
        foreach (var child in Directory.GetDirectories(path)) CheckTree(child);
    }

    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        try {
            var root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                    "Programs", "FolioHistory");
            var self = Assembly.GetExecutingAssembly().Location;
            if (args.Length == 0) {
                if (!String.Equals(Path.GetDirectoryName(self), root, StringComparison.OrdinalIgnoreCase))
                    throw new IOException("Run the installed uninstaller from Windows Settings.");
                // Run outside the installation so its executable can also be removed.
                var helper = Path.Combine(Path.GetTempPath(), "FolioHistory-Uninstall-" + Guid.NewGuid().ToString("N") + ".exe");
                File.Copy(self, helper);
                Process.Start(new ProcessStartInfo(helper, "--remove " + Process.GetCurrentProcess().Id) {
                    UseShellExecute = false, CreateNoWindow = true
                });
                return 0;
            }
            int parentId;
            if (args.Length != 2 || args[0] != "--remove" || !Int32.TryParse(args[1], out parentId))
                throw new ArgumentException("Invalid uninstall arguments.");
            try {
                using (var parent = Process.GetProcessById(parentId)) {
                    if (!parent.WaitForExit(10000)) throw new IOException("The uninstaller is busy. Please try again.");
                }
            } catch (ArgumentException) { /* Launcher has already exited. */ }
            if (MessageBox.Show("Remove Doc-Ver for this account? Your documents and history will be kept.",
                    Title, MessageBoxButtons.OKCancel, MessageBoxIcon.Question,
                    MessageBoxDefaultButton.Button2) != DialogResult.OK) return 0;

            var folders = VersionFolders(root);
            foreach (var process in Process.GetProcessesByName("FolioHistory")) {
                using (process) {
                    if (process.HasExited) continue;
                    var exe = process.MainModule.FileName;
                    foreach (var folder in folders)
                        if (String.Equals(exe, Path.Combine(folder, "FolioHistory.exe"), StringComparison.OrdinalIgnoreCase))
                            throw new IOException("Close Doc-Ver, then try uninstalling again.");
                }
            }
            foreach (var folder in folders) Directory.Delete(folder, true);
            File.Delete(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Doc-Ver.lnk"));
            Registry.CurrentUser.DeleteSubKeyTree(@"Software\Classes\foliohistory", false);
            File.Delete(Path.Combine(root, "Uninstall.ps1"));
            File.Delete(Path.Combine(root, "Uninstall.exe"));
            if (Directory.Exists(root) && Directory.GetFileSystemEntries(root).Length == 0) Directory.Delete(root);
            Registry.CurrentUser.DeleteSubKeyTree(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\FolioHistory", false);
            MessageBox.Show("Doc-Ver has been uninstalled. Your documents and history have been kept.",
                            Title, MessageBoxButtons.OK, MessageBoxIcon.Information);
            return 0;
        } catch (Exception error) {
            MessageBox.Show(error.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
