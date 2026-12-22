# Scans the installer with Windows Defender and prints its fingerprint. Fails on a threat.
$ErrorActionPreference = 'Stop'
$installer = Resolve-Path dist\Congenial-Doodle-Setup.exe
$scanner = "$env:ProgramFiles\Windows Defender\MpCmdRun.exe"
"SHA-256 of the installer: $((Get-FileHash $installer).Hash)"

# Asks Microsoft about fingerprints, and never sends it a file.
Set-MpPreference -SubmitSamplesConsent NeverSend -MAPSReporting Advanced
& $scanner -SignatureUpdate
"Defender's list of threats: $((Get-MpComputerStatus).AntivirusSignatureVersion)"

function Test-Clean($path) {
  & $scanner -Scan -ScanType 3 -File $path -DisableRemediation | Out-Host
  $LASTEXITCODE -eq 0
}

# The harmless file that every scanner must report. If it doesn't, no scan means anything.
$control = Join-Path $env:RUNNER_TEMP 'control.txt'
$text = 'X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR' + '-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*'
[IO.File]::WriteAllText($control, $text)
if (Test-Clean $control) { throw "Defender isn't working here, so the installer wasn't checked." }
if (-not (Test-Clean $installer)) { throw 'Defender reports a threat in the installer.' }
if (-not (Test-Clean (Resolve-Path 'dist\Congenial Doodle'))) { throw 'Defender reports a threat in the app.' }
'Defender found no threats.'
exit 0
