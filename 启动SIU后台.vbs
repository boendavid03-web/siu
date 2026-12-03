Option Explicit
' 开机自启动入口：静默启动 SIU 桌面版，并直接进入托盘后台。
Dim shell, fso, scriptDir, pywPath, pythonw
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
pywPath = fso.BuildPath(scriptDir, "SIU桌面版.pyw")
shell.CurrentDirectory = scriptDir

pythonw = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Python310\pythonw.exe"

If fso.FileExists(pythonw) Then
    shell.Run """" & pythonw & """ """ & pywPath & """ --tray", 1, False
Else
    shell.Run """" & pywPath & """ --tray", 1, False
End If
