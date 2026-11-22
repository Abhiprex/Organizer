' Starts Organizer with no black window. Double-click it. Add --tray to start hidden in the tray.
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
args = ""
For Each a In WScript.Arguments
  args = args & " " & a
Next
shell.CurrentDirectory = folder
On Error Resume Next
shell.Run "pythonw """ & folder & "\organizer_app.py""" & args, 0, False
If Err.Number <> 0 Then
  Err.Clear
  shell.Run "pyw """ & folder & "\organizer_app.py""" & args, 0, False
End If
