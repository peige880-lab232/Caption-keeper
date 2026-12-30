Option Explicit

Dim shell, fso, folder, pythonw, script, args
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = folder
pythonw = shell.ExpandEnvironmentStrings("%LocalAppData%") & "\Programs\Python\Python312\pythonw.exe"
script = folder & "\caption_keeper.py"
args = " -B " & Chr(34) & script & Chr(34)

If fso.FileExists(pythonw) Then
  shell.Run Chr(34) & pythonw & Chr(34) & args, 1, False
ElseIf fso.FileExists(shell.ExpandEnvironmentStrings("%SystemRoot%") & "\pyw.exe") Then
  shell.Run "pyw.exe -3.12" & args, 1, False
Else
  MsgBox "Install Python 3.12 x64 and the packages in requirements.txt.", vbCritical, "Caption Keeper 2.0"
End If
