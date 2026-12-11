#Requires -Version 5.1
<#
    Cohere Transcriber - Windows installer.

    Run this file from the repository folder after you download or clone it:

        scripts\install-windows.bat

    The script does five things:
      1. finds a Python 3.11 or newer
      2. creates .venv
      3. installs the CPU build of torch and the app
      4. checks every dependency and every import
      5. offers to start the app

    It does not change anything outside the .venv folder and the pip cache.
    Every failure prints a plain-English reason and the exact fix.
#>

[CmdletBinding()]
param(
    [switch]$NoStart
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvDir = Join-Path $RepoRoot '.venv'
$VenvPython = Join-Path $VenvDir 'Scripts\python.exe'
$Steps = 5
$script:CurrentStep = 0

# ---------------------------------------------------------------- output helpers

function Write-Banner {
    Write-Host ''
    Write-Host '================================================' -ForegroundColor Cyan
    Write-Host ' Cohere Transcriber - Windows installer' -ForegroundColor Cyan
    Write-Host '================================================' -ForegroundColor Cyan
    Write-Host ''
    Write-Host "Folder: $RepoRoot"
}

function Write-Step {
    param([string]$Text)
    $script:CurrentStep = $script:CurrentStep + 1
    Write-Host ''
    Write-Host "[$($script:CurrentStep)/$Steps] $Text" -ForegroundColor Cyan
}

function Write-Ok {
    param([string]$Text)
    Write-Host "       ok: $Text" -ForegroundColor Green
}

function Write-Note {
    param([string]$Text)
    Write-Host "       $Text" -ForegroundColor DarkGray
}

function Write-Warn {
    param([string]$Text)
    Write-Host "       warning: $Text" -ForegroundColor Yellow
}

function Stop-WithError {
    param(
        [string]$Title,
        [string]$Reason,
        [string]$Fix
    )
    Write-Host ''
    Write-Host '================================================' -ForegroundColor Red
    Write-Host " INSTALL STOPPED: $Title" -ForegroundColor Red
    Write-Host '================================================' -ForegroundColor Red
    if ($Reason) {
        Write-Host ''
        Write-Host 'What happened:'
        Write-Host "  $Reason"
    }
    if ($Fix) {
        Write-Host ''
        Write-Host 'How to fix it:' -ForegroundColor Yellow
        Write-Host $Fix
    }
    Write-Host ''
    Write-Host 'The app is not installed yet. Nothing outside the .venv folder was changed.'
    Write-Host ''
    Write-Host 'Press Enter to close this window.'
    Read-Host | Out-Null
    exit 1
}

function Invoke-Checked {
    param(
        [string]$Title,
        [string]$Reason,
        [string]$Fix,
        [scriptblock]$Action
    )
    & $Action
    if ($LASTEXITCODE -ne 0) {
        Stop-WithError -Title $Title -Reason $Reason -Fix $Fix
    }
}

# ---------------------------------------------------------------- python lookup

function Test-PythonVersion {
    param([string]$Exe, [string[]]$Prefix)
    $code = 'import sys; print(sys.version_info[0] * 100 + sys.version_info[1])'
    $output = & $Exe @Prefix -c $code 2>$null
    if ($LASTEXITCODE -ne 0) { return 0 }
    if (-not $output) { return 0 }
    return [int]($output | Select-Object -First 1)
}

function Find-Python {
    $found = $null

    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($version in @('3.13', '3.12', '3.11')) {
            $score = Test-PythonVersion -Exe 'py' -Prefix @("-$version")
            if ($score -ge 311) {
                $found = @{ Exe = 'py'; Prefix = @("-$version"); Score = $score }
                break
            }
        }
    }

    if (-not $found) {
        foreach ($name in @('python', 'python3')) {
            $command = Get-Command $name -ErrorAction SilentlyContinue
            if (-not $command) { continue }
            if ($command.Source -like '*\WindowsApps\*') {
                Write-Note "ignored the Microsoft Store stub at $($command.Source)"
                continue
            }
            $score = Test-PythonVersion -Exe $name -Prefix @()
            if ($score -ge 311) {
                $found = @{ Exe = $name; Prefix = @(); Score = $score }
                break
            }
        }
    }

    return $found
}

# ---------------------------------------------------------------- start

Write-Banner

if (-not (Test-Path (Join-Path $RepoRoot 'pyproject.toml'))) {
    Stop-WithError -Title 'Wrong folder' `
        -Reason "pyproject.toml is not in $RepoRoot. The script must stay inside the project folder." `
        -Fix @"
1. Download the repository again from GitHub:
     https://github.com/Na-Cly/cohere-transcriber
2. Use the green "Code" button, then "Download ZIP".
3. Extract the ZIP. Keep the whole folder together.
4. Run scripts\install-windows.bat inside the extracted folder.
"@
}

$drive = $null
try {
    $drive = (Get-Item $RepoRoot).PSDrive
} catch {
    $drive = $null
}
if ($drive -and $drive.Free) {
    $freeGB = [math]::Round($drive.Free / 1GB, 1)
    if ($drive.Free -lt 6GB) {
        Write-Warn "only $freeGB GB free on $($drive.Name):. The install needs about 6 GB."
    } else {
        Write-Note "disk space: $freeGB GB free"
    }
}

# ---------------------------------------------------------------- 1. python

Write-Step 'Looking for Python 3.11 or newer'

$python = Find-Python
if (-not $python) {
    Stop-WithError -Title 'Python 3.11 or newer was not found' `
        -Reason 'Windows has no usable Python, or the installed Python is older than 3.11.' `
        -Fix @"
1. Open this page in a browser:
     https://www.python.org/downloads/windows/
2. Download "Windows installer (64-bit)" for Python 3.12.
3. Run the installer.
4. IMPORTANT: on the first screen, tick the box "Add python.exe to PATH".
5. Click "Install Now" and wait for it to finish.
6. Close this window completely.
7. Open the project folder again and double-click scripts\install-windows.bat.

If Python is already installed, open a new Command Prompt and run:
     py --version
It must print 3.11 or newer.
"@
}

$major = [math]::Floor($python.Score / 100)
$minor = $python.Score % 100
$launcher = $python.Exe
if ($python.Prefix.Count -gt 0) {
    $launcher = "$($python.Exe) $($python.Prefix -join ' ')"
}
Write-Ok "Python $major.$minor found ($launcher)"

# ---------------------------------------------------------------- 2. venv

Write-Step 'Creating the virtual environment in .venv'

if (Test-Path $VenvPython) {
    Write-Note 'a .venv folder already exists, it will be reused'
} else {
    Invoke-Checked -Title 'The virtual environment could not be created' `
        -Reason 'Python could not write the .venv folder, or the venv module is missing.' `
        -Fix @"
1. Close any program that uses the folder and try again.
2. If the error above says "Permission denied", move the project to your own folder,
   for example C:\Users\<your name>\cohere-transcriber, and run the script again.
3. If it says "No module named venv", repair Python:
     Settings > Apps > Python > Modify > Repair.
"@ `
        -Action { & $python.Exe @($python.Prefix) -m venv $VenvDir }
}

if (-not (Test-Path $VenvPython)) {
    Stop-WithError -Title 'The virtual environment is incomplete' `
        -Reason ".venv was created but $VenvPython is missing." `
        -Fix @"
1. Delete the .venv folder.
2. Run scripts\install-windows.bat again.
If it fails the same way, install Python 3.12 from python.org instead of the Microsoft Store.
"@
}
Write-Ok "python $major.$minor in .venv"

# ---------------------------------------------------------------- 3. pip and torch

Write-Step 'Installing pip, then the CPU build of torch (about 200 MB)'

Invoke-Checked -Title 'pip could not be upgraded' `
    -Reason 'Windows could not reach pypi.org, or a firewall blocked the download.' `
    -Fix @"
1. Check the internet connection: open https://pypi.org in a browser.
2. If you are on a work or school network, ask for the proxy address, then run:
     `$env:HTTPS_PROXY = "http://proxy:port"
   and start the script again.
3. If a VPN is on, turn it off and try again.
"@ `
    -Action { & $VenvPython -m pip install --upgrade pip setuptools wheel --disable-pip-version-check }

Write-Note 'torch is the largest download. The CPU build avoids a 2 GB CUDA download.'
Write-Note 'torch and torchaudio must come from the same index, or torchaudio is a CUDA build.'
& $VenvPython -m pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.9.1+cpu" "torchaudio==2.9.1+cpu" --disable-pip-version-check
if ($LASTEXITCODE -ne 0) {
    Write-Warn 'the CPU build was not available for this Python version'
    Write-Note 'falling back to the default builds from PyPI, the download is larger'
    & $VenvPython -m pip install torch torchaudio --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) {
        Stop-WithError -Title 'torch could not be installed' `
            -Reason 'The torch download failed. This is almost always the network.' `
            -Fix @"
1. Open https://pypi.org in a browser to confirm the internet works.
2. Delete the .venv folder and run the script again.
3. If you use a VPN or a proxy, turn it off, or set HTTPS_PROXY, then try again.
4. Free disk space if the drive is full. torch needs about 2 GB.
"@
    }
}
Write-Ok 'torch and torchaudio installed'

# ---------------------------------------------------------------- 4. the app

Write-Step 'Installing Cohere Transcriber'

Invoke-Checked -Title 'The app could not be installed' `
    -Reason 'pip failed while installing the project dependencies.' `
    -Fix @"
1. Read the red pip error above. It names the package that failed.
2. Install that package alone to see the full error:
     .venv\Scripts\python -m pip install <package name>
3. If the error mentions "Microsoft Visual C++", install the build tools:
     https://visualstudio.microsoft.com/visual-cpp-build-tools/
4. Then run scripts\install-windows.bat again.
"@ `
    -Action { & $VenvPython -m pip install -e $RepoRoot --disable-pip-version-check }
Write-Ok 'app installed'

# ---------------------------------------------------------------- 5. verify

Write-Step 'Checking the installation'

& $VenvPython (Join-Path $RepoRoot 'scripts\check_install.py')
$checkCode = $LASTEXITCODE

if ($checkCode -ne 0) {
    Stop-WithError -Title 'The installation check found a problem' `
        -Reason 'One or more dependencies are missing or broken. The check above names each one.' `
        -Fix @"
1. Every failed line prints a "fix:" command. Run that exact command.
2. Run the check again:
     .venv\Scripts\python scripts\check_install.py
3. When every line says [ ok ], start the app:
     .venv\Scripts\transcriber.exe
"@
}

Write-Host ''
Write-Host '================================================' -ForegroundColor Green
Write-Host ' Installation finished' -ForegroundColor Green
Write-Host '================================================' -ForegroundColor Green
Write-Host ''
Write-Host ' Start the app any time with:'
Write-Host '   .venv\Scripts\transcriber.exe' -ForegroundColor White
Write-Host ' or double-click run-windows.bat in the project folder.'
Write-Host ''
Write-Host ' First start downloads the model once (912 MB).'
Write-Host ' The first sentence takes a few seconds while the model loads.'
Write-Host ''

if (-not $NoStart) {
    Write-Host 'Start the app now? [Y/n] ' -NoNewline
    $answer = Read-Host
    if ($answer -eq '' -or $answer -match '^[Yy]') {
        & (Join-Path $VenvDir 'Scripts\transcriber.exe')
    } else {
        Write-Host 'Start it later with .venv\Scripts\transcriber.exe'
    }
}

Write-Host ''
Write-Host 'Press Enter to close this window.'
Read-Host | Out-Null
