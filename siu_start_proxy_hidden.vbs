Option Explicit
' 看门狗拉起代理用：WScript 静默启动，不产生控制台窗口。
Dim shell, fso, scriptDir, py, proxyScript
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
proxyScript = fso.BuildPath(scriptDir, "siu_deepseek_proxy.py")
py = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Python310\python.exe"
If Not fso.FileExists(py) Then py = "python.exe"
shell.CurrentDirectory = scriptDir

shell.Run """" & py & """ """ & proxyScript & """", 0, False
