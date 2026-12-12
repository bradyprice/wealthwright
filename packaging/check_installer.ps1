# Installs the built installer, uses the app for real, updates over it, and uninstalls it. Run by the release workflow
# on a throwaway computer. Don't run it on one where you use Wealthwright.
$ErrorActionPreference = 'Stop'
if (-not $env:CI) { throw 'This is for the release workflow only.' }
$setup = (Get-ChildItem dist\Wealthwright-Setup-*.exe)[0].FullName
$app = "$env:LOCALAPPDATA\Programs\Wealthwright"
$data = "$env:LOCALAPPDATA\Wealthwright\finance.db"

function Wait-Version {
    foreach ($i in 1..60) {
        try { return Invoke-RestMethod http://127.0.0.1:8765/api/version } catch { Start-Sleep -Milliseconds 500 }
    }
    if (Test-Path "$env:LOCALAPPDATA\Wealthwright\log.txt") { Get-Content "$env:LOCALAPPDATA\Wealthwright\log.txt" }
    throw 'The app never answered.'
}
function Run-Setup { $p = Start-Process $setup '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -Wait -PassThru; if ($p.ExitCode) { throw "Setup failed: $($p.ExitCode)" } }
function Start-App { Start-Process "$app\python\pythonw.exe" "`"$app\app.py`" --no-browser" -WorkingDirectory $app }

Run-Setup
if (-not (Test-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Wealthwright.lnk")) { throw 'No Start menu shortcut.' }
Start-App
$v = Wait-Version
"Running: $($v.app) $($v.version)"
Invoke-RestMethod http://127.0.0.1:8765/api/accounts -Method Post -ContentType application/json -Body '{"name":"Test checking","type":"checking","balance":12345}' | Out-Null
if (-not (Test-Path $data)) { throw 'The data is not where it should be.' }

$hello = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' | & "$app\python\python.exe" "$app\mcp_server.py" --db $data
if ("$hello" -notmatch 'Wealthwright') { throw "The AI connector didn't answer: $hello" }
'The AI connector answers.'

Run-Setup   # over the running copy, as an update would
try { Invoke-RestMethod http://127.0.0.1:8765/api/version | Out-Null; throw 'still running' } catch { if ("$_" -match 'still running') { throw 'The update did not close the running copy.' } }
Start-App
Wait-Version | Out-Null
$b = Invoke-RestMethod http://127.0.0.1:8765/api/bootstrap
if ($b.accounts.name -notcontains 'Test checking') { throw 'The update lost the data.' }
'Updating keeps the data.'

$u = Start-Process "$app\unins000.exe" '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -Wait -PassThru
Start-Sleep 3
if (Test-Path "$app\app.py") { throw 'Uninstalling left the program behind.' }
if (-not (Test-Path $data)) { throw 'Uninstalling deleted the data.' }
'Uninstalling removes the program and keeps the data.'
