' Start PocketCompute Watch without a console window (uses .venv next to this file).
' Opening it starts the server; quitting it stops the server.
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = dir
sh.Run """" & dir & "\.venv\Scripts\pythonw.exe"" -m pocketcompute watch", 0, False
