Option Explicit
' Launch the bridge with no console window. Used by presence.cmd start, Start.cmd and the Startup shortcut.
' Prefers the packaged GTA6Presence.exe and falls back to pythonw.exe + bridge.py in the source tree.
Dim fso, shell, here, exe, pythonw, command
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

here = fso.GetParentFolderName(WScript.ScriptFullName)
exe = fso.BuildPath(here, "GTA6Presence.exe")

If fso.FileExists(exe) Then
    command = Chr(34) & exe & Chr(34)
Else
    pythonw = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Python313\pythonw.exe"
    If Not fso.FileExists(pythonw) Then
        pythonw = "pythonw.exe"
    End If
    command = Chr(34) & pythonw & Chr(34) & " " & Chr(34) & fso.BuildPath(here, "bridge.py") & Chr(34)
End If

shell.CurrentDirectory = here
shell.Run command, 0, False
