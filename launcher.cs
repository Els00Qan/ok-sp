// Windows entry point for the portable Standard edition (Desktop .NET Framework).
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("OK-SP 白银之城助手")]
[assembly: AssemblyProduct("OK-SP 标准版")]
[assembly: AssemblyDescription("白银之城助手 · 便携启动器")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("0.1.3.0")]
[assembly: AssemblyInformationalVersion("0.1.3")]

internal static class Launcher
{
    [STAThread]
    private static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(root, @"data\python\pythonw.exe");
        string script = Path.Combine(root, @"data\app\app.py");
        bool check = args.Length == 1 && args[0] == "--self-test";
        try
        {
            if (!File.Exists(python) || !File.Exists(script))
                throw new FileNotFoundException("缺少 data 目录中的程序文件。请完整解压压缩包，再启动 ok-sp.exe。");

            // Passing only these fixed options keeps shell quoting out of the launch path.
            var info = new ProcessStartInfo {
                FileName = python,
                Arguments = "-E -s -B -X utf8 \"data\\app\\app.py\" --standard" +
                            (check ? " --self-test" : ""),
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            using (var session = Process.Start(info))
            {
                session.WaitForExit();
                if (session.ExitCode != 0 && !check)
                    throw new InvalidOperationException(
                        "启动失败或程序意外退出。请确认目录可写，并查看 logs\\assistant.log。\n退出代码 " +
                        session.ExitCode.ToString());
                return session.ExitCode;
            }
        }
        catch (Exception ex)
        {
            if (!check)
                MessageBox.Show(ex.Message, "OK-SP 白银之城助手", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
