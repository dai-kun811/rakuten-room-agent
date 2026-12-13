[CmdletBinding()]
param(
    [switch]$Preview
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$worker = Join-Path $projectRoot "src\room_x_schedule_worker.py"
$catalog = Join-Path $projectRoot "config\room-x-helpful-cards.json"
$policy = Join-Path $projectRoot "config\room-x-publication-policy.json"
$publicationControl = Join-Path $projectRoot ".local\room-worker\x-publisher\publication-control.json"
$tokenStore = Join-Path $projectRoot ".local\room-worker\x-publisher\oauth-token.dpapi"
$taskName = "RakutenROOMXPublisher"

foreach ($path in @($python, $worker, $catalog, $policy)) {
    if (-not (Test-Path -LiteralPath $path)) {
        throw "Required file was not found: $path"
    }
}

if ($Preview) {
    [pscustomobject]@{
        TaskName = $taskName
        Schedule = "Monday 09:10, Thursday 20:10"
        Mode = "HelpfulOnlyRestartTrial"
        MultipleInstances = "IgnoreNew"
        StartWhenAvailable = $false
        ExecutionLimitMinutes = 10
        TokenStoreConfigured = Test-Path -LiteralPath $tokenStore
        ClientIdConfigured = -not [string]::IsNullOrWhiteSpace($env:X_OAUTH_CLIENT_ID)
        TrialStartDate = $env:X_TRIAL_START_DATE
        TrialEndDate = $env:X_TRIAL_END_DATE
        ApprovedMonthlyBudgetUsd = $env:X_APPROVED_MONTHLY_BUDGET_USD
        AuthorizedWriter = "official_api"
        PublicationControlConfigured = Test-Path -LiteralPath $publicationControl
        State = "Preview"
    }
    return
}

$principal = New-ScheduledTaskPrincipal `
    -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) `
    -LogonType Interactive `
    -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
$action = New-ScheduledTaskAction `
    -Execute $python `
    -Argument ('"{0}" --apply' -f $worker) `
    -WorkingDirectory $projectRoot
$triggers = @(
    New-ScheduledTaskTrigger -Weekly -WeeksInterval 1 -DaysOfWeek Monday -At "09:10"
    New-ScheduledTaskTrigger -Weekly -WeeksInterval 1 -DaysOfWeek Thursday -At "20:10"
)
$task = New-ScheduledTask `
    -Action $action `
    -Trigger $triggers `
    -Principal $principal `
    -Settings $settings `
    -Description "Official X API publisher: two reviewed helpful posts per week during the bounded restart trial; promotions remain held."

if (-not (Test-Path -LiteralPath $tokenStore)) {
    throw "X OAuth token store is not configured. Run the approved OAuth setup first."
}
if (-not (Test-Path -LiteralPath $publicationControl)) {
    throw "X publication control is missing. Verify that the native scheduled queue is empty before enabling the API writer."
}
if ([string]::IsNullOrWhiteSpace($env:X_OAUTH_CLIENT_ID)) {
    throw "X_OAUTH_CLIENT_ID is not configured for the current user."
}
foreach ($name in @("X_TRIAL_START_DATE", "X_TRIAL_END_DATE", "X_APPROVED_MONTHLY_BUDGET_USD")) {
    if ([string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name))) {
        throw "$name is not configured for the current user."
    }
}

Register-ScheduledTask -TaskName $taskName -InputObject $task -Force | Out-Null
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName, State
