param(
    [string]$ScriptPath = "src\run_robot.py",
    [int[]]$RobotIds = 1..10,
    [string]$HubNamePrefix = "Held-",
    [switch]$Sequential
)

# Ensure .venv is created and synced via uv before deploying
& (Join-Path $PSScriptRoot "venv.ps1")
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$pybricksdevExe = Join-Path $PSScriptRoot ".venv\Scripts\pybricksdev.exe"
if (-not (Test-Path $pybricksdevExe)) {
    Write-Host "[ERROR] 'pybricksdev.exe' not found at '$pybricksdevExe'." -ForegroundColor Red
    exit 1
}

# Sync config.toml -> src/shared/generated_config.py so hubs receive latest settings
& $venvPython -m host.config_sync
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] Failed to sync config.toml for hub deployment." -ForegroundColor Red
    exit $LASTEXITCODE
}

$activeScenario = (& $venvPython -m host.config_sync --print-scenario).Trim()
$deployMode = if ($Sequential) { "Sequential" } else { "Parallel" }

Write-Host "`n=====================================================" -ForegroundColor Cyan
Write-Host " Deploying '$ScriptPath' to $($RobotIds.Count) Pybricks Hubs ($deployMode)" -ForegroundColor Cyan
Write-Host " Active Scenario : $activeScenario" -ForegroundColor Yellow
Write-Host "=====================================================" -ForegroundColor Cyan

$Success = @()
$Failed  = @()

if ($Sequential) {
    $index = 0
    foreach ($id in $RobotIds) {
        $index++
        $hubName = "$HubNamePrefix$id"
        Write-Host "`n[$index/$($RobotIds.Count)] Connecting to '$hubName' over BLE..." -ForegroundColor Cyan

        # --no-wait uploads the script to the hub, starts it (entering Standby mode),
        # and immediately disconnects so we can move on to the next robot.
        & $pybricksdevExe run ble --name "$hubName" --no-wait "$ScriptPath"

        if ($LASTEXITCODE -eq 0) {
            Write-Host "  [OK] '$hubName' updated and running in Standby!" -ForegroundColor Green
            $Success += $hubName
        } else {
            Write-Host "  [FAIL] Could not deploy to '$hubName' (is the hub turned on and not connected to the browser?)" -ForegroundColor Red
            $Failed += $hubName
        }
    }
} else {
    $tempDir = Join-Path ([System.IO.Path]::GetTempPath()) ("pybricks_deploy_" + [System.Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $tempDir -Force | Out-Null

    $jobs = @()

    try {
        Write-Host "`nStarting parallel BLE deployments for $($RobotIds.Count) hubs..." -ForegroundColor Cyan

        for ($i = 0; $i -lt $RobotIds.Count; $i++) {
            $id = $RobotIds[$i]
            $hubName = "$HubNamePrefix$id"
            $stdoutFile = Join-Path $tempDir "robot_${i}_${id}.stdout.log"
            $stderrFile = Join-Path $tempDir "robot_${i}_${id}.stderr.log"

            # --no-wait uploads the script to the hub, starts it (entering Standby mode),
            # and immediately disconnects so all hubs can be deployed concurrently.
            $argString = "run ble --name `"$hubName`" --no-wait `"$ScriptPath`""
            $proc = Start-Process `
                -FilePath $pybricksdevExe `
                -ArgumentList $argString `
                -NoNewWindow `
                -PassThru `
                -RedirectStandardOutput $stdoutFile `
                -RedirectStandardError $stderrFile

            # Caching Handle ensures ExitCode is reliably populated on Windows PowerShell 5.1
            $null = $proc.Handle

            $jobs += [PSCustomObject]@{
                Id         = $id
                HubName    = $hubName
                Process    = $proc
                StdoutFile = $stdoutFile
                StderrFile = $stderrFile
            }
        }

        foreach ($job in $jobs) {
            $job.Process.WaitForExit()
            $exitCode = $job.Process.ExitCode

            Write-Host "`n[$($job.Id)/$($RobotIds.Count)] Connecting to '$($job.HubName)' over BLE..." -ForegroundColor Cyan

            if (Test-Path $job.StdoutFile) {
                $stdout = Get-Content -Path $job.StdoutFile -Raw
                if (-not [string]::IsNullOrEmpty($stdout)) {
                    Write-Host $stdout.TrimEnd("`r", "`n")
                }
            }
            if (Test-Path $job.StderrFile) {
                $stderr = Get-Content -Path $job.StderrFile -Raw
                if (-not [string]::IsNullOrEmpty($stderr)) {
                    Write-Host $stderr.TrimEnd("`r", "`n")
                }
            }

            if ($exitCode -eq 0) {
                Write-Host "  [OK] '$($job.HubName)' updated and running in Standby!" -ForegroundColor Green
                $Success += $job.HubName
            } else {
                Write-Host "  [FAIL] Could not deploy to '$($job.HubName)' (is the hub turned on and not connected to the browser?)" -ForegroundColor Red
                $Failed += $job.HubName
            }
        }
    } finally {
        foreach ($job in $jobs) {
            if ($null -ne $job.Process -and -not $job.Process.HasExited) {
                try { $job.Process.Kill() } catch {}
            }
        }
        if (Test-Path $tempDir) {
            Remove-Item -Path $tempDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

Write-Host "`n=====================================================" -ForegroundColor Cyan
Write-Host " Deployment Summary" -ForegroundColor Cyan
Write-Host "=====================================================" -ForegroundColor Cyan
Write-Host "Succeeded ($($Success.Count)): $($Success -join ', ')" -ForegroundColor Green
if ($Failed.Count -gt 0) {
    Write-Host "Failed    ($($Failed.Count)): $($Failed -join ', ')" -ForegroundColor Red
    Write-Host "`nTip: To retry only failed robots, run:" -ForegroundColor Yellow
    $retryIds = ($Failed | ForEach-Object { $_ -replace "^$HubNamePrefix", "" }) -join ","
    $seqFlag = if ($Sequential) { " -Sequential" } else { "" }
    Write-Host "  .\deploy.ps1$seqFlag -RobotIds $retryIds" -ForegroundColor Yellow
}
