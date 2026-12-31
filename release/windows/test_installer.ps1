# Installs the old version, upgrades to the new one, starts it, and uninstalls it. Checks that the
# user's data survives every step. Used by .github/workflows/windows.yml.
# It uses this account's real data folder, so run it only on a computer without Papyrus on it.
param([Parameter(Mandatory)][string]$Version, [string]$Folder = "dist\installer")
$ErrorActionPreference = "Stop"

$app = Join-Path $env:LOCALAPPDATA "Programs\Papyrus Tést folder"      # spaces and accents on purpose
$data = Join-Path $env:LOCALAPPDATA "Papyrus Research"
if ((Test-Path $app) -or (Test-Path $data)) { throw "Papyrus is already on this computer; nothing was changed." }

function Assert($condition, [string]$message) {
    if (-not $condition) { throw "FAILED: $message" }
    Write-Host "ok   $message"
}
function Run([string]$file, [string[]]$arguments, [int]$seconds = 600) {
    $process = Start-Process $file -ArgumentList $arguments -PassThru
    if (-not $process.WaitForExit($seconds * 1000)) { $process.Kill(); throw "$file did not finish in $seconds seconds" }
    return $process.ExitCode
}
function Setup([string]$number, [string[]]$more = @()) {
    Run (Join-Path $Folder "PapyrusSetup-$number.exe") ($more + @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER"))
}

Assert ((Setup "0.0.1" @("/DIR=`"$app`"")) -eq 0) "the older version installs without administrator rights"
Assert (Test-Path "$app\Papyrus.exe") "the program is where it should be"

New-Item -ItemType Directory -Force $data | Out-Null
$keep = Join-Path $data "user-file.txt"
$project = Join-Path $env:USERPROFILE "Documents\My Project.pdfproj"
New-Item -ItemType Directory -Force (Split-Path $project) | Out-Null
Set-Content $keep "mine"
Set-Content $project "mine"
Set-Content "$app\_internal\left-over.txt" "old"

Assert ((Setup $Version) -eq 0) "the new version installs over the old one"
Assert (-not (Test-Path "$app\_internal\left-over.txt")) "old program files are gone after the upgrade"
Assert ((Get-Content $keep) -eq "mine") "settings survive the upgrade"
$entries = @(Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*" |
    Where-Object { $_.PSObject.Properties["DisplayName"] -and $_.DisplayName -like "Papyrus*" })
Assert ($entries.Count -eq 1) "Windows lists Papyrus once"
Assert ($entries[0].DisplayVersion -eq $Version) "Windows lists the new version"

$classes = "HKCU:\Software\Classes"
Assert ((Get-Item "$classes\.pdfproj").GetValue("") -eq "Papyrus.Project") "project files belong to Papyrus"
Assert ((Get-Item "$classes\Papyrus.Project\shell\open\command").GetValue("") -eq "`"$app\Papyrus.exe`" `"%1`"") "a double-click passes the project to Papyrus"

foreach ($name in "openalex_journals.sqlite", "doaj_journals.sqlite", "retraction_watch.sqlite") {
    $installed = Get-ChildItem "$app\_internal\assets\journal_data\$name" -ErrorAction SilentlyContinue
    $source = "assets\journal_data\$name"
    Assert ($installed -and (Get-FileHash $installed).Hash -eq (Get-FileHash $source).Hash) "$name is installed unchanged"
}
$old = @(Get-ChildItem "$app" -Recurse -Include "metrics.db", "default_english.json")
Assert ($old.Count -eq 0) "the withdrawn journal and dictionary files are not installed"

# The self-check runs with the network closed for Papyrus: journal data must work offline.
$rules = @()
try {
    foreach ($exe in @(Get-ChildItem "$app" -Recurse -Include "Papyrus.exe", "QtWebEngineProcess.exe")) {
        $rules += New-NetFirewallRule -DisplayName "Papyrus offline test $($exe.Name)" -Direction Outbound -Program $exe.FullName -Action Block
    }
} catch { Write-Host "::warning::The network could not be closed, so this run does not prove offline use: $_" }
$report = Join-Path (Get-Location) "selfcheck-installed.json"
$code = Run "$app\Papyrus.exe" @("--self-check", "`"$report`"") 300
if (Test-Path $report) { Get-Content $report }
$rules | Remove-NetFirewallRule
Assert ($code -eq 0) "the installed program loads all its parts ($($rules.Count) programs without network)"

$window = Start-Process "$app\Papyrus.exe" -PassThru
Start-Sleep -Seconds 45
Assert (-not $window.HasExited) "the program starts and keeps running"
$window.Refresh()
Write-Host "     window title: $($window.MainWindowTitle)"
Assert ($window.MainWindowHandle -ne 0) "it shows a window"
$window.CloseMainWindow() | Out-Null
if (-not $window.WaitForExit(30000)) { $window.Kill(); Write-Host "::warning::Papyrus did not close within 30 seconds" }
Assert (Test-Path "$data\logs\papyrus.log") "the log is written to the data folder"

$uninstaller = Get-ChildItem "$app\unins*.exe" | Select-Object -First 1
Assert ((Run $uninstaller.FullName @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")) -eq 0) "it uninstalls"
Start-Sleep -Seconds 5
Assert (-not (Test-Path "$app\Papyrus.exe")) "the program is gone"
Assert (-not (Test-Path "$classes\Papyrus.Project")) "project files no longer point to the removed program"
Assert ((Get-Content $keep) -eq "mine") "settings survive the uninstall"
Assert ((Get-Content $project) -eq "mine") "projects survive the uninstall"
