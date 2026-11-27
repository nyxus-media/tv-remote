Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = baseDir & "\.venv\Scripts\pythonw.exe"

extraArgs = ""
For Each arg In WScript.Arguments
    extraArgs = extraArgs & " """ & arg & """"
Next

shell.CurrentDirectory = baseDir
shell.Run """" & pythonw & """ -m tv_remote" & extraArgs, 0, False
