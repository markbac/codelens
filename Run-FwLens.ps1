# FWLens is now CodeLens. This script is kept so existing shortcuts and CI jobs keep working;
# it runs Run-CodeLens.ps1 with the same arguments. Use Run-CodeLens.ps1 instead.
Write-Host "[codelens] Run-FwLens.ps1 is now Run-CodeLens.ps1" -ForegroundColor DarkGray
& (Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "Run-CodeLens.ps1") @args
exit $LASTEXITCODE
