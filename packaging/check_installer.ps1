# Installs the built installer, uses the app for real, updates over it, and uninstalls it. Run by the release workflow
# on a throwaway computer. Don't run it on one where you use Wealthwright.
$ErrorActionPreference = 'Stop'
if (-not $env:CI) { throw 'This is for the release workflow only.' }
$setup = (Get-ChildItem dist\Wealthwright-Setup-*.exe)[0].FullName
$app = "$env:LOCALAPPDATA\Programs\Wealthwright"
$data = "$env:LOCALAPPDATA\Wealthwright\finance.db"

function Wait-Version {
    foreach ($i in 1..120) {
        try { return Invoke-RestMethod http://127.0.0.1:8765/api/version } catch { Start-Sleep -Milliseconds 500 }
    }
    if (Test-Path "$env:LOCALAPPDATA\Wealthwright\log.txt") { Get-Content "$env:LOCALAPPDATA\Wealthwright\log.txt" }
    if (Test-Path "$env:TEMP\Wealthwright-update") { Get-ChildItem "$env:TEMP\Wealthwright-update" | Format-Table Name, Length, LastWriteTime | Out-String }
    Get-Process pythonw, Wealthwright-Setup* -ErrorAction SilentlyContinue | Format-Table Id, Name, StartTime | Out-String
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
if (-not (Invoke-RestMethod http://127.0.0.1:8765/api/whatsnew?all=1).sections) { throw 'What''s new has nothing to show.' }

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

# Updating itself: pretend this installer is a newer version that has been downloaded, then click Update now.
$fake = "$env:TEMP\Wealthwright-update\Wealthwright-Setup-99.0.0.exe"
New-Item -ItemType Directory -Force (Split-Path $fake) | Out-Null
Copy-Item $setup $fake
$sha = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
$size = (Get-Item $setup).Length
Push-Location $app
& "$app\python\python.exe" -c "import json, sys, store; store.save_settings(store.connect(sys.argv[1]), {'update_checked': '9999999999', 'update_latest': json.dumps({'version': '99.0.0', 'sha256': sys.argv[2], 'size': int(sys.argv[3])})})" $data $sha $size
Pop-Location
$u = Invoke-RestMethod http://127.0.0.1:8765/api/updates
if (-not $u.ready) { throw "The app didn't see the waiting update: $($u | ConvertTo-Json -Compress)" }
$before = (Get-Process pythonw | Select-Object -ExpandProperty Id)
Invoke-RestMethod http://127.0.0.1:8765/api/updates/install -Method Post -ContentType application/json -Body '{}' | Out-Null
Start-Sleep 5
Wait-Version | Out-Null
$after = (Get-Process pythonw | Select-Object -ExpandProperty Id)
if (-not ($after | Where-Object { $before -notcontains $_ })) { throw 'Update now did not start a fresh copy.' }
if (-not (Test-Path "$fake.tried")) { throw 'The update was not run by the app.' }
$b = Invoke-RestMethod http://127.0.0.1:8765/api/bootstrap
if ($b.accounts.name -notcontains 'Test checking') { throw 'Updating itself lost the data.' }
if ($b.update.problem -notmatch "didn't install") { throw 'An update that left the old version did not say so.' }
'Update now installs the new version and opens it again.'
Remove-Item -Recurse -Force (Split-Path $fake)

$u = Start-Process "$app\unins000.exe" '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -Wait -PassThru
Start-Sleep 3
if (Test-Path "$app\app.py") { throw 'Uninstalling left the program behind.' }
if (-not (Test-Path $data)) { throw 'Uninstalling deleted the data.' }
'Uninstalling removes the program and keeps the data.'
