param(
    [Parameter(Mandatory = $true)]
    [string]$Installer,

    [string]$ExpectedVersion = ""
)

$ErrorActionPreference = "Stop"

$installerPath = (Resolve-Path -LiteralPath $Installer).Path
$installDir = Join-Path ([System.IO.Path]::GetTempPath()) ("eqsl-smoke-" + [guid]::NewGuid().ToString("N"))

Write-Host "Installing $installerPath into $installDir"
$installArgs = @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=`"$installDir`"")
$install = Start-Process -FilePath $installerPath `
    -ArgumentList $installArgs `
    -Wait -PassThru
if ($install.ExitCode -ne 0) {
    throw "Installer exited with $($install.ExitCode)"
}

$exe = Join-Path $installDir "eQSL_Card_Downloader.exe"
if (-not (Test-Path -LiteralPath $exe)) {
    throw "Installed executable not found: $exe"
}

if ($ExpectedVersion) {
    $versionFile = Join-Path $installDir "_internal\VERSION"
    if (-not (Test-Path -LiteralPath $versionFile)) {
        throw "Installed VERSION file not found: $versionFile"
    }
    $actualVersion = (Get-Content -LiteralPath $versionFile -Raw).Trim()
    if ($actualVersion -ne $ExpectedVersion) {
        throw "Installed version '$actualVersion' does not match '$ExpectedVersion'"
    }
    Write-Host "Installed version: $actualVersion"
}

Write-Host "Launching GUI..."
$app = Start-Process -FilePath $exe -WorkingDirectory $installDir -PassThru
try {
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 500
        $app.Refresh()
        if ($app.HasExited) {
            throw "GUI exited with code $($app.ExitCode)"
        }
        if ($app.MainWindowHandle -ne 0) {
            Write-Host "GUI is running (PID $($app.Id), title '$($app.MainWindowTitle)')"
            return
        }
    }
    throw "GUI did not show a window within 15 seconds"
}
finally {
    $app.Refresh()
    if (-not $app.HasExited) {
        Stop-Process -Id $app.Id -Force
    }
}
