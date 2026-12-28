# Simulate account lookup and the event metadata on a non-domain test machine.
$start=[datetime]::UtcNow
function Get-CimInstance($ClassName) {
 if($ClassName -eq 'Win32_Process'){
  [pscustomobject]@{ProcessId=42;CreationDate=$start;Name='app.exe';ExecutablePath='C:\app.exe'}
 }
}
function Get-Process([switch]$IncludeUserName) {
 [pscustomobject]@{Id=42;UserName='DOMAIN\alice';StartTime=$start}
}
function Get-WinEvent {
 $event=[pscustomobject]@{TimeCreated=$start.AddSeconds($delay)}
 $event | Add-Member -MemberType ScriptMethod -Name ToXml -Value {
  '<Event><EventData><Data Name="NewProcessId">0x2a</Data><Data Name="NewProcessName">C:\app.exe</Data><Data Name="SubjectUserSid">S-1-5-18</Data></EventData></Event>'
 }
 $event
}
function Get-NetConnectionProfile { throw 'No adapters' }
foreach($delay in @(0,60)){
 $data=(& "$PSScriptRoot/../Agent/Shared/NetworkContext.ps1" | ConvertFrom-Json)
 $row=$data.processes[0]
 if($row.running_as -ne 'DOMAIN\alice'){throw 'Missing process account'}
 if($delay -eq 0 -and $row.started_by -ne 'NT AUTHORITY\SYSTEM'){throw 'Missing creator'}
 if($delay -gt 0 -and $row.started_by){throw 'Wrong launch matched'}
}
'Account checks passed'
