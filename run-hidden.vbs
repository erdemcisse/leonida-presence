Option Explicit
' Launch the bridge with pythonw.exe so no console window appears.
' Used by presence.cmd start and by the Startup shortcut.
Dim fso, shell, here, pythonw, command
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

here = fso.GetParentFolderName(WScript.ScriptFullName)

pythonw = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Python313\pythonw.exe"
If Not fso.FileExists(pythonw) Then
    pythonw = "pythonw.exe"
End If

command = Chr(34) & pythonw & Chr(34) & " " & Chr(34) & fso.BuildPath(here, "bridge.py") & Chr(34)
shell.CurrentDirectory = here
shell.Run command, 0, False
