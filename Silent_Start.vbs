Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

strPath = fso.GetParentFolderName(WScript.ScriptFullName)
parentPath = fso.GetParentFolderName(strPath)

pyExe = fso.BuildPath(parentPath, "venv\Scripts\pythonw.exe")
If Not fso.FileExists(pyExe) Then
    pyExe = fso.BuildPath(strPath, "venv\Scripts\pythonw.exe")
End If

scriptPath = fso.BuildPath(strPath, "launcher_tray.py")

If fso.FileExists(pyExe) And fso.FileExists(scriptPath) Then
    ' 強制設定 UTF-8 編碼環境變數，避免繁體中文 Windows (CP950) 造成 MCP 連線錯誤
    WshShell.Environment("PROCESS")("PYTHONIOENCODING") = "utf-8"
    WshShell.Environment("PROCESS")("PYTHONUTF8") = "1"

    strCommand = """" & pyExe & """ """ & scriptPath & """"
    WshShell.Run strCommand, 0, False
Else
    MsgBox "Error: Files not found." & vbCrLf & "Python: " & pyExe & vbCrLf & "Script: " & scriptPath
End If
