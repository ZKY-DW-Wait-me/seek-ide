<#
.SYNOPSIS
    Repackage an already-built CanMV IDE K230 Windows build tree into an IFW installer.

.DESCRIPTION
    This is a manual repackaging helper; the primary build entry point is make.py.
    It installs the current CMake build tree into build\install, copies the Qt
    translations, archives bin/lib/share, and calls qt-creator\scripts\packageIfw.py.

    Version, Qt and IFW are detected automatically unless passed explicitly:
      * Version : last `set(IDE_VERSION "...")` in qt-creator\cmake\QtCreatorIDEBranding.cmake
      * Qt      : -QtDir, $env:QTDIR / $env:QT_ROOT_DIR, qmake on PATH, or Qt 6.5.x
                  MinGW under D:\QT or C:\Qt (baseline toolchain: Qt 6.5.3 mingw_64)
      * IFW     : -IfwDir, $env:IFDIR, binarycreator on PATH, or
                  <QtRoot>\Tools\QtInstallerFramework\<version> (baseline: 4.7)

    The script can be run from the repository root (it reuses .\build) or from
    inside a configured build directory (historical usage).

.PARAMETER Version
    IDE version override. Default: read from qt-creator\cmake\QtCreatorIDEBranding.cmake.

.PARAMETER QtDir
    Qt mingw_64 directory containing bin\qmake.exe and translations\.
    Default: auto-detected (Qt 6.5.3 mingw_64).

.PARAMETER IfwDir
    Qt Installer Framework directory containing bin\binarycreator.exe and
    bin\archivegen.exe. Default: auto-detected (IFW 4.7).

.PARAMETER BuildDir
    Configured CMake build directory (must contain CMakeCache.txt).
    Default: current directory if it contains CMakeCache.txt, otherwise <repo>\build.

.PARAMETER OutputName
    Installer base name, written as <OutputName>.exe in BuildDir.
    Default: canmv-ide-<Version> (historical package.ps1 naming).
    Note: make.py names its installer canmv-ide-windows-<Version>.exe; pass that
    name here if identical naming is required.

.PARAMETER DryRun
    Resolve and print the packaging configuration without running cmake,
    archivegen or packageIfw.py. Useful for checking paths before a build.

.EXAMPLE
    .\package.ps1 -DryRun

.EXAMPLE
    .\package.ps1

.EXAMPLE
    .\package.ps1 -QtDir 'D:\QT\6.5.3\mingw_64' -IfwDir 'D:\QT\Tools\QtInstallerFramework\4.7'
#>
[CmdletBinding()]
param(
    [string]$Version = '',
    [string]$QtDir = '',
    [string]$IfwDir = '',
    [string]$BuildDir = '',
    [string]$OutputName = '',
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

$RepoRoot = $PSScriptRoot
$BrandingFile = Join-Path $RepoRoot 'qt-creator\cmake\QtCreatorIDEBranding.cmake'
$PackageScript = Join-Path $RepoRoot 'qt-creator\scripts\packageIfw.py'

function Resolve-Version {
    if ($Version) {
        return $Version
    }
    if (-not (Test-Path -LiteralPath $BrandingFile -PathType Leaf)) {
        throw "qt-creator submodule is not initialized: missing '$BrandingFile'. Run 'git submodule update --init --recursive' first, or pass -Version."
    }
    $found = @(Select-String -LiteralPath $BrandingFile -Pattern 'set\(IDE_VERSION\s+"([^"]+)"\)' -AllMatches |
        ForEach-Object { $_.Matches } |
        ForEach-Object { $_.Groups[1].Value })
    if ($found.Count -eq 0) {
        throw "Could not find set(IDE_VERSION `"...`") in '$BrandingFile'. Pass -Version."
    }
    return $found[-1]
}

function Resolve-QtDir {
    if ($QtDir) {
        if (-not (Test-Path -LiteralPath (Join-Path $QtDir 'bin\qmake.exe') -PathType Leaf)) {
            throw "Invalid -QtDir '$QtDir': bin\qmake.exe not found."
        }
        if (-not (Test-Path -LiteralPath (Join-Path $QtDir 'translations') -PathType Container)) {
            throw "Invalid -QtDir '$QtDir': translations directory not found."
        }
        return (Resolve-Path -LiteralPath $QtDir).Path
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    foreach ($envDir in @($env:QTDIR, $env:QT_ROOT_DIR)) {
        if ($envDir) { $candidates.Add($envDir) }
    }
    $qmakeCmd = Get-Command qmake.exe -ErrorAction SilentlyContinue
    if ($qmakeCmd) {
        $candidates.Add((Split-Path (Split-Path $qmakeCmd.Source -Parent) -Parent))
    }
    foreach ($root in @('D:\QT', 'C:\Qt')) {
        if (Test-Path -LiteralPath $root -PathType Container) {
            $versionDirs = @(Get-ChildItem -LiteralPath $root -Directory -Filter '6.5.*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
            foreach ($versionDir in $versionDirs) {
                $candidates.Add((Join-Path $versionDir.FullName 'mingw_64'))
            }
        }
    }
    $candidates.Add('D:\QT\6.5.3\mingw_64')
    $candidates.Add('C:\Qt\6.5.3\mingw_64')

    foreach ($candidate in $candidates) {
        if ($candidate -and
            (Test-Path -LiteralPath (Join-Path $candidate 'bin\qmake.exe') -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $candidate 'translations') -PathType Container)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    throw "Qt 6.5.x MinGW directory not found. Pass -QtDir (e.g. -QtDir 'D:\QT\6.5.3\mingw_64'), set QTDIR, or add qmake to PATH."
}

function Resolve-IfwDir {
    if ($IfwDir) {
        if (-not (Test-Path -LiteralPath (Join-Path $IfwDir 'bin\binarycreator.exe') -PathType Leaf)) {
            throw "Invalid -IfwDir '$IfwDir': bin\binarycreator.exe not found."
        }
        if (-not (Test-Path -LiteralPath (Join-Path $IfwDir 'bin\archivegen.exe') -PathType Leaf)) {
            throw "Invalid -IfwDir '$IfwDir': bin\archivegen.exe not found."
        }
        return (Resolve-Path -LiteralPath $IfwDir).Path
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    foreach ($envDir in @($env:IFDIR, $env:IFW_DIR)) {
        if ($envDir) { $candidates.Add($envDir) }
    }
    $bcCmd = Get-Command binarycreator.exe -ErrorAction SilentlyContinue
    if ($bcCmd) {
        $candidates.Add((Split-Path (Split-Path $bcCmd.Source -Parent) -Parent))
    }
    foreach ($root in @('D:\QT\Tools\QtInstallerFramework', 'C:\Qt\Tools\QtInstallerFramework')) {
        if (Test-Path -LiteralPath $root -PathType Container) {
            $versionDirs = @(Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
            foreach ($versionDir in $versionDirs) {
                $candidates.Add($versionDir.FullName)
            }
        }
    }
    foreach ($pattern in @('D:\QT\Tools\QtIFW-*', 'C:\Qt\Tools\QtIFW-*', 'C:\Qt\QtIFW-*')) {
        $dirs = @(Get-ChildItem -Path $pattern -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
        foreach ($dir in $dirs) {
            $candidates.Add($dir.FullName)
        }
    }
    $candidates.Add('D:\QT\Tools\QtInstallerFramework\4.7.0')
    $candidates.Add('D:\QT\Tools\QtInstallerFramework\4.7')
    $candidates.Add('C:\Qt\QtIFW-4.7.0')

    foreach ($candidate in $candidates) {
        if ($candidate -and
            (Test-Path -LiteralPath (Join-Path $candidate 'bin\binarycreator.exe') -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $candidate 'bin\archivegen.exe') -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    throw "Qt Installer Framework directory not found. Pass -IfwDir (e.g. -IfwDir 'D:\QT\Tools\QtInstallerFramework\4.7'), set IFDIR, or add binarycreator to PATH."
}

function Resolve-CMake {
    param([string]$IfwDirHint)
    $cmd = Get-Command cmake.exe -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    if ($env:CMAKEDIR) {
        $candidates.Add((Join-Path $env:CMAKEDIR 'bin\cmake.exe'))
    }
    $toolsRoots = @()
    if ($IfwDirHint) {
        $toolsRoots += (Split-Path (Split-Path $IfwDirHint -Parent) -Parent)
    }
    $toolsRoots += @('D:\QT\Tools', 'C:\Qt\Tools')
    foreach ($toolsRoot in $toolsRoots) {
        if ($toolsRoot -and (Test-Path -LiteralPath $toolsRoot -PathType Container)) {
            $cmakeDirs = @(Get-ChildItem -LiteralPath $toolsRoot -Directory -Filter 'CMake*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
            foreach ($cmakeDir in $cmakeDirs) {
                $candidates.Add((Join-Path $cmakeDir.FullName 'bin\cmake.exe'))
            }
        }
    }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    throw "CMake not found. Add cmake to PATH or install it under <QtRoot>\Tools\CMake_64."
}

function Resolve-Python {
    foreach ($name in @('python', 'python3', 'py')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) {
            return $cmd.Source
        }
    }
    throw "Python not found on PATH. Install Python 3 (needed for packageIfw.py)."
}

function Resolve-BuildDir {
    if ($BuildDir) {
        if (-not (Test-Path -LiteralPath $BuildDir -PathType Container)) {
            throw "Build directory '$BuildDir' does not exist."
        }
        $resolved = (Resolve-Path -LiteralPath $BuildDir).Path
        if (-not $DryRun -and -not (Test-Path -LiteralPath (Join-Path $resolved 'CMakeCache.txt') -PathType Leaf)) {
            throw "Build directory '$resolved' is not configured: CMakeCache.txt not found. Run 'python make.py ...' first, or pass a configured -BuildDir."
        }
        return $resolved
    }

    $cwd = (Get-Location).Path
    if (Test-Path -LiteralPath (Join-Path $cwd 'CMakeCache.txt') -PathType Leaf) {
        return $cwd
    }
    $defaultBuild = Join-Path $RepoRoot 'build'
    if (-not $DryRun -and -not (Test-Path -LiteralPath (Join-Path $defaultBuild 'CMakeCache.txt') -PathType Leaf)) {
        throw "No configured CMake build tree found (looked in '$cwd' and '$defaultBuild'). Run 'python make.py ...' first, or pass -BuildDir."
    }
    return $defaultBuild
}

$Version = Resolve-Version
$QtDir = Resolve-QtDir
$IfwDir = Resolve-IfwDir
$BuildDir = Resolve-BuildDir
$cmakeExe = Resolve-CMake -IfwDirHint $IfwDir
$pythonExe = Resolve-Python

if (-not (Test-Path -LiteralPath $PackageScript -PathType Leaf)) {
    throw "qt-creator submodule is not initialized: missing '$PackageScript'. Run 'git submodule update --init --recursive'."
}
if (-not $OutputName) {
    $OutputName = "canmv-ide-$Version"
}

$ArchiveName = "canmv-ide-windows-$Version-installer-archive.7z"
$ArchivePath = Join-Path $BuildDir $ArchiveName
$InstallDir = Join-Path $BuildDir 'install'
$InstallerPath = Join-Path $BuildDir ($OutputName + '.exe')
$ArchivegenExe = Join-Path $IfwDir 'bin\archivegen.exe'

Write-Host 'CanMV IDE K230 Windows packaging configuration'
Write-Host "  Repository root : $RepoRoot"
Write-Host "  IDE version     : $Version"
Write-Host "  Qt directory    : $QtDir"
Write-Host "  IFW directory   : $IfwDir"
Write-Host "  CMake           : $cmakeExe"
Write-Host "  Python          : $pythonExe"
Write-Host "  Build directory : $BuildDir"
Write-Host "  Installer       : $InstallerPath"
Write-Host "  Archive         : $ArchivePath"

if ($DryRun) {
    Write-Host 'Dry run: no files were created or modified.'
    exit 0
}

$env:PATH = (Join-Path $IfwDir 'bin') + ';' + (Join-Path $QtDir 'bin') + ';' + $env:PATH

Push-Location -LiteralPath $BuildDir
try {
    if (Test-Path -LiteralPath $InstallDir) {
        Remove-Item -LiteralPath $InstallDir -Recurse -Force
    }

    & $cmakeExe --install . --prefix install
    if ($LASTEXITCODE -ne 0) {
        throw "cmake --install failed with exit code $LASTEXITCODE."
    }
    & $cmakeExe --install . --prefix install --component Dependencies
    if ($LASTEXITCODE -ne 0) {
        throw "cmake --install --component Dependencies failed with exit code $LASTEXITCODE."
    }

    Push-Location -LiteralPath $InstallDir
    try {
        $TranslationsDest = Join-Path $InstallDir 'share\qtcreator'
        if (-not (Test-Path -LiteralPath $TranslationsDest -PathType Container)) {
            New-Item -ItemType Directory -Path $TranslationsDest -Force | Out-Null
        }
        Copy-Item -LiteralPath (Join-Path $QtDir 'translations') -Destination $TranslationsDest -Recurse -Force

        & $ArchivegenExe $ArchivePath bin lib share
        if ($LASTEXITCODE -ne 0) {
            throw "archivegen failed with exit code $LASTEXITCODE."
        }
    } finally {
        Pop-Location
    }

    & $pythonExe -u $PackageScript -i $IfwDir -v $Version -a $ArchiveName $OutputName
    if ($LASTEXITCODE -ne 0) {
        throw "packageIfw.py failed with exit code $LASTEXITCODE."
    }

    Write-Host "Installer written to: $InstallerPath"
} finally {
    Pop-Location
}
