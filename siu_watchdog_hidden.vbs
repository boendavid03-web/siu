Option Explicit
' 计划任务入口：用 wscript 这个 GUI 子系统进程启动 PowerShell，避免每隔几分钟闪一下终端。
Dim shell, fso, scriptDir, ps1
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
ps1 = fso.BuildPath(scriptDir, "siu_watchdog.ps1")
shell.CurrentDirectory = scriptDir

shell.Run "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & ps1 & """", 0, False
