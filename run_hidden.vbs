Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
sh.Run "cmd /c """ & fso.GetParentFolderName(WScript.ScriptFullName) & "\auto_update.bat""", 0, False
