Option Explicit
' 守护常驻进程入口：由 wscript 静默启动 daemon，不产生控制台窗口。
' 与 siu_watchdog_hidden.vbs 区分：本 VBS 拉起的是常驻 siu_watchdog_daemon.ps1。
Dim shell, fso, scriptDir, ps1
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
ps1 = fso.BuildPath(scriptDir, "siu_watchdog_daemon.ps1")
shell.CurrentDirectory = scriptDir

shell.Run "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & ps1 & """", 0, False
