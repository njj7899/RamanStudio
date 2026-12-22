using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Windows.Forms;

// Runs outside the portable app. Move only known package entries, never delete a user folder.
class Updater {
    static string stage = AppDomain.CurrentDomain.BaseDirectory;
    static string app, old, fresh;
    static readonly string[] names = {"_internal","samples","notices","LICENSE","00-試用說明.txt","SHA256SUMS.txt","RamanStudio.exe"};
    static void Move(string from, string to, string name) {
        string a=Path.Combine(from,name), b=Path.Combine(to,name);
        for(int n=0;;n++) {
            try {
                if(Directory.Exists(a)) Directory.Move(a,b); else File.Move(a,b);
                return;
            } catch(IOException) { if(n>=20) throw; Thread.Sleep(200); }
        }
    }
    static Process Launch(string expected) {
        var info=new ProcessStartInfo(Path.Combine(app,"RamanStudio.exe"));
        info.UseShellExecute=false;
        info.WorkingDirectory=app;
        info.EnvironmentVariables["PYINSTALLER_RESET_ENVIRONMENT"]="1";
        if(expected!=null) info.EnvironmentVariables["RAMAN_UPDATE_EVENT"]=expected;
        return Process.Start(info);
    }
    [STAThread]
    static int Main(string[] args) {
        var saved=new List<string>(); var placed=new List<string>();
        bool exited=false;
        try {
            if(args.Length!=2) return 2;
            using(var parent=Process.GetProcessById(int.Parse(args[0]))) {
                var file=new FileInfo(parent.MainModule.FileName);
                app=file.DirectoryName;
                if(file.Name!="RamanStudio.exe" || !String.Equals(app,Directory.GetParent(stage.TrimEnd(Path.DirectorySeparatorChar)).FullName,StringComparison.OrdinalIgnoreCase)) return 3;
                old=Path.Combine(stage,"backup");
                fresh=Path.Combine(stage,"RamanStudio");
                if(!File.Exists(Path.Combine(fresh,"RamanStudio.exe"))) return 4;
                File.WriteAllText(Path.Combine(stage,"waiting"),"");
                while(!parent.WaitForExit(200))
                    if(File.Exists(Path.Combine(stage,"cancel"))) return 5;
                if(!File.Exists(Path.Combine(stage,"apply"))) return 5;
                exited=true;
            }
            Directory.CreateDirectory(old);
            foreach(string name in names) {
                string current=Path.Combine(app,name);
                if(File.Exists(current)||Directory.Exists(current)) {
                    Move(app,old,name); saved.Add(name);
                }
            }
            foreach(string name in names) {
                Move(fresh,app,name); placed.Add(name);
            }
            string token="RamanStudioUpdate-"+Guid.NewGuid().ToString("N")+"-"+args[1];
            using(var ready=new EventWaitHandle(false,EventResetMode.ManualReset,token))
            using(var child=Launch(token)) {
                for(int n=0;n<600;n++) {
                    if(ready.WaitOne(100) && !child.HasExited) return 0;
                    if(child.HasExited) throw new Exception("新版啟動失敗");
                }
                if(!child.HasExited) { child.Kill(); child.WaitForExit(10000); }
                throw new Exception("新版啟動逾時");
            }
        } catch(Exception e) {
            string msg=e.Message;
            if(exited) {
                try {
                    placed.Reverse(); saved.Reverse();
                    foreach(string name in placed) Move(app,fresh,name);
                    foreach(string name in saved) Move(old,app,name);
                    Launch(null);
                    msg+="\n已恢復舊版。";
                } catch(Exception err) { msg+="\n請檢查備份 "+old+"\n"+err.Message; }
            }
            File.WriteAllText(Path.Combine(stage,"failure.txt"),msg);
            MessageBox.Show(msg,"RamanStudio 更新失敗",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return 1;
        }
    }
}
