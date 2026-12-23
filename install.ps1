[CmdletBinding()]
param(
    [switch]$CliOnly,
    [switch]$SkillsOnly,
    [string]$Version = "",
    [string]$FromSource = "",
    [string[]]$Agent = @(),
    [string[]]$Skill = @(),
    [switch]$Yes,
    [switch]$NoInstallUv
)

$ErrorActionPreference = "Stop"

$RepoSlug = "ikudev/difycult"
$RepoUrl = "https://github.com/ikudev/difycult.git"
$PypiPackage = "difycult"

if ($CliOnly -and $SkillsOnly) {
    throw "-CliOnly and -SkillsOnly cannot be used together."
}

function Find-Uv {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    $candidates = @(
        (Join-Path $HOME ".local\bin\uv.exe"),
        (Join-Path $HOME ".cargo\bin\uv.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) {
            return $candidate
        }
    }
    return $null
}

function Test-Interactive {
    return [Environment]::UserInteractive -and -not [Console]::IsInputRedirected
}

function Install-DifycultCli {
    $uvBin = Find-Uv
    if (-not $uvBin) {
        if ($NoInstallUv) {
            throw "'uv' is not installed and -NoInstallUv was set. Install uv from https://docs.astral.sh/uv/getting-started/installation/"
        }
        Write-Host "==> Installing uv..."
        # uv's installer refuses to run under the default Restricted policy, so bypass it for this child process only.
        & powershell -NoProfile -ExecutionPolicy ByPass -Command "Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression"
        if ($LASTEXITCODE -ne 0) {
            throw "uv installation failed with exit code $LASTEXITCODE"
        }
        $uvBin = Find-Uv
        if (-not $uvBin) {
            throw "uv installation finished, but 'uv' was not found on PATH."
        }
    }

    if ($FromSource) {
        $pkgSpec = $FromSource
    } elseif ($Version) {
        $pkgSpec = "git+${RepoUrl}@${Version}"
    } else {
        $pkgSpec = $PypiPackage
    }

    Write-Host "==> Installing difycult CLI from $pkgSpec..."
    & $uvBin tool install --upgrade --force $pkgSpec
    if ($LASTEXITCODE -ne 0) {
        throw "uv tool install failed with exit code $LASTEXITCODE"
    }

    $toolBinDir = (& $uvBin tool dir --bin 2>$null)
    if (-not $toolBinDir) {
        $toolBinDir = Join-Path $HOME ".local\bin"
    }
    $difycultCmd = Get-Command difycult -ErrorAction SilentlyContinue
    $difycultBin = if ($difycultCmd) { $difycultCmd.Source } else { Join-Path $toolBinDir "difycult.exe" }
    if (Test-Path $difycultBin) {
        $ver = & $difycultBin --version
        Write-Host "==> Installed $ver"
        if (-not $difycultCmd) {
            Write-Host "[NOTE] Add $toolBinDir to your PATH to invoke 'difycult' directly."
        }
    }
}

function Install-DifycultSkills {
    # Plain `npx` resolves to npx.ps1, which the default Restricted execution policy blocks.
    $npxCmd = Get-Command npx.cmd, npx.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $npxCmd) {
        if ($SkillsOnly) {
            throw "'npx' (Node.js) is required to install agent skills."
        }
        Write-Warning "'npx' not found; skipping agent skills installation. Install Node.js, then run: npx skills add $RepoSlug"
        return
    }

    Write-Host "==> Installing difycult agent skills from $RepoSlug..."
    $npxArgs = @("--yes", "skills", "add", $RepoSlug)
    if ($Yes -or -not (Test-Interactive)) {
        $npxArgs += "-y"
    }
    foreach ($a in $Agent) {
        if ($a) { $npxArgs += @("--agent", $a) }
    }
    foreach ($s in $Skill) {
        if ($s) { $npxArgs += @("--skill", $s) }
    }

    & $npxCmd.Source @npxArgs
    if ($LASTEXITCODE -ne 0) {
        throw "npx skills add failed with exit code $LASTEXITCODE"
    }
}

function Test-ShouldInstallSkills {
    if ($SkillsOnly -or $Yes -or $Agent.Count -gt 0 -or $Skill.Count -gt 0) {
        return $true
    }
    if (-not (Test-Interactive)) {
        return $true
    }
    while ($true) {
        $reply = Read-Host "Also install difycult agent skills via npx skills? [Y/n]"
        $trimmed = if ($null -eq $reply) { "" } else { $reply.Trim().ToLowerInvariant() }
        if ($trimmed -eq "" -or $trimmed -eq "y" -or $trimmed -eq "yes") {
            return $true
        }
        if ($trimmed -eq "n" -or $trimmed -eq "no") {
            Write-Host "==> Skipping agent skills. You can install them later with: npx skills add $RepoSlug"
            return $false
        }
        Write-Host "Please answer y or n."
    }
}

if (-not $SkillsOnly) {
    Install-DifycultCli
}

if ((-not $CliOnly) -and (Test-ShouldInstallSkills)) {
    Install-DifycultSkills
}

Write-Host "[SUCCESS] difycult installation complete."
