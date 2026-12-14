param(
    [ValidateRange(1024, 65535)]
    [int]$Port = 8875,
    [switch]$Offline,
    [switch]$NoBrowser,
    [switch]$CheckOnly,
    [switch]$ConfigureAI,
    [switch]$ChatGPTSubscription,
    [switch]$ConfigureLaw,
    [switch]$ManageKeys
)

# Both launch locations use the same per-user Windows DPAPI store.
function Read-RememberedKeys([string]$Path) {
    if (-not [IO.File]::Exists($Path)) { return }
    Add-Type -AssemblyName System.Security
    try {
        $plain = [Security.Cryptography.ProtectedData]::Unprotect(
            [IO.File]::ReadAllBytes($Path), $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
        $record = [Text.Encoding]::UTF8.GetString($plain) | ConvertFrom-Json -ErrorAction Stop
        if ($record.Version -ne 1 -or $record.MapKey -isnot [string] -or $record.LawOC -isnot [string]) {
            throw 'Invalid format'
        }
        return $record
    } catch {
        Write-Warning '저장한 인증값을 열 수 없습니다. 설정창에서 다시 입력하고 저장하세요.'
    } finally {
        if ($plain) { [Array]::Clear($plain, 0, $plain.Length) }
    }
}

function Write-RememberedKeys([string]$Path, $Settings) {
    if (-not $Settings.Remember -or (-not $Settings.MapKey -and -not $Settings.LawOC)) {
        if ([IO.File]::Exists($Path)) { [IO.File]::Delete($Path) }
        return
    }
    Add-Type -AssemblyName System.Security
    $folder = [IO.Path]::GetDirectoryName($Path)
    [void][IO.Directory]::CreateDirectory($folder)
    $temporary = [IO.Path]::Combine($folder, [IO.Path]::GetRandomFileName())
    try {
        $data = @{Version=1; MapKey=$Settings.MapKey; LawOC=$Settings.LawOC} | ConvertTo-Json -Compress
        $plain = [Text.Encoding]::UTF8.GetBytes($data)
        $cipher = [Security.Cryptography.ProtectedData]::Protect(
            $plain, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
        [IO.File]::WriteAllBytes($temporary, $cipher)
        if ([IO.File]::Exists($Path)) {
            [IO.File]::Replace($temporary, $Path, [System.Management.Automation.Language.NullString]::Value)
        } else {
            [IO.File]::Move($temporary, $Path)
        }
    } catch {
        throw '인증값을 저장하지 못했습니다. Windows 사용자 폴더의 쓰기 권한을 확인하세요.'
    } finally {
        if ($plain) { [Array]::Clear($plain, 0, $plain.Length) }
        if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
    }
}

function Show-APIConfigurationDialog {
    param([string]$Address, [string]$MapKey = '', [string]$LawOC = '', [bool]$Remember = $false, [bool]$SettingsOnly = $false)
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $taskForm = New-Object System.Windows.Forms.Form
    $taskForm.Text = '규모검토 · API 연결 설정'
    $taskForm.ClientSize = New-Object System.Drawing.Size(650, 430)
    $taskForm.StartPosition = 'CenterScreen'
    $taskForm.FormBorderStyle = 'FixedDialog'
    $taskForm.MaximizeBox = $false
    $taskForm.MinimizeBox = $false
    $taskForm.AutoScaleMode = 'Dpi'
    $taskForm.Font = New-Object System.Drawing.Font('Malgun Gothic', 10)
    $taskIntro = New-Object System.Windows.Forms.Label
    $taskIntro.Text = "지도와 법규 인증값을 한 번에 입력하세요. Ctrl+V로 붙여넣을 수 있습니다.`r`n‘이 계정에 기억’을 선택하면 다음 시작부터 자동으로 연결합니다."
    $taskIntro.SetBounds(20, 18, 610, 50)
    $taskMapLabel = New-Object System.Windows.Forms.Label
    $taskMapLabel.Text = '브이월드 API 키 · 지도 / 필지 조회'
    $taskMapLabel.SetBounds(20, 83, 610, 24)
    $taskMap = New-Object System.Windows.Forms.TextBox
    $taskMap.Name = 'vworld-key'
    $taskMap.UseSystemPasswordChar = $true
    $taskMap.ShortcutsEnabled = $true
    $taskMap.MaxLength = 512
    $taskMap.Text = $MapKey
    $taskMap.SetBounds(20, 113, 515, 28)
    $taskClearMap = New-Object System.Windows.Forms.Button
    $taskClearMap.Name = 'clear-vworld-key'
    $taskClearMap.Text = '비우기'
    $taskClearMap.SetBounds(545, 111, 85, 32)
    $taskClearMap.Add_Click({ $taskMap.Clear(); $taskMap.Focus() })
    $taskLawLabel = New-Object System.Windows.Forms.Label
    $taskLawLabel.Text = '법제처 OC 인증값 · 법규 조회 (선택)'
    $taskLawLabel.SetBounds(20, 163, 610, 24)
    $taskLaw = New-Object System.Windows.Forms.TextBox
    $taskLaw.Name = 'law-oc'
    $taskLaw.UseSystemPasswordChar = $true
    $taskLaw.ShortcutsEnabled = $true
    $taskLaw.MaxLength = 512
    $taskLaw.Text = $LawOC
    $taskLaw.SetBounds(20, 193, 515, 28)
    $taskClearLaw = New-Object System.Windows.Forms.Button
    $taskClearLaw.Name = 'clear-law-oc'
    $taskClearLaw.Text = '비우기'
    $taskClearLaw.SetBounds(545, 191, 85, 32)
    $taskClearLaw.Add_Click({ $taskLaw.Clear(); $taskLaw.Focus() })
    $taskHint = New-Object System.Windows.Forms.Label
    $taskHint.Text = "OC를 비워두면 공용 법령 MCP로 조회합니다. 입력 시 MCP에 전달됩니다.`r`n브이월드에 등록할 서비스 주소: $Address"
    $taskHint.SetBounds(20, 233, 610, 46)
    $taskReveal = New-Object System.Windows.Forms.CheckBox
    $taskReveal.Name = 'show-api-values'
    $taskReveal.Text = '입력값 보기'
    $taskReveal.SetBounds(20, 288, 200, 28)
    $taskReveal.Add_CheckedChanged({
        $taskMap.UseSystemPasswordChar = -not $taskReveal.Checked
        $taskLaw.UseSystemPasswordChar = -not $taskReveal.Checked
    })
    $taskRemember = New-Object System.Windows.Forms.CheckBox
    $taskRemember.Name = 'remember-api-keys'
    $taskRemember.Text = '이 계정에 기억 (Windows 암호화)'
    $taskRemember.Checked = $Remember
    $taskRemember.SetBounds(225, 288, 400, 28)
    $taskValidation = New-Object System.Windows.Forms.Label
    $taskValidation.Name = 'api-validation'
    $taskValidation.SetBounds(20, 323, 610, 26)
    $taskStart = New-Object System.Windows.Forms.Button
    $taskStart.Name = 'start-with-key'
    $taskStart.Text = if ($SettingsOnly) { '설정 저장' } else { '입력한 설정으로 시작' }
    $taskStart.SetBounds(165, 372, 180, 36)
    $taskStart.Add_Click({
        if ($taskMap.Text.Trim() -match '[\s\p{Cc}]' -or $taskLaw.Text.Trim() -match '[\s\p{Cc}]') {
            $taskValidation.Text = '각 칸에 공백이나 줄바꿈 없이 인증값 한 개만 입력하세요.'
            return
        }
        $taskForm.DialogResult = 'OK'
    })
    $taskSkip = New-Object System.Windows.Forms.Button
    $taskSkip.Name = 'start-without-key'
    $taskSkip.Text = if ($SettingsOnly) { '저장한 키 삭제' } else { '이번만 키 없이 시작' }
    $taskSkip.SetBounds(355, 372, 155, 36)
    $taskSkip.DialogResult = 'Ignore'
    $taskCancel = New-Object System.Windows.Forms.Button
    $taskCancel.Name = 'cancel-start'
    $taskCancel.Text = '취소'
    $taskCancel.SetBounds(520, 372, 110, 36)
    $taskCancel.DialogResult = 'Cancel'
    $taskForm.Controls.AddRange(@($taskIntro,$taskMapLabel,$taskMap,$taskClearMap,$taskLawLabel,$taskLaw,$taskClearLaw,$taskHint,$taskReveal,$taskRemember,$taskValidation,$taskStart,$taskSkip,$taskCancel))
    $taskForm.AcceptButton = $taskStart
    $taskForm.CancelButton = $taskCancel
    $taskForm.Add_Shown({ $taskMap.Focus() })
    try {
        $taskResult = $taskForm.ShowDialog()
        return [PSCustomObject]@{ Cancelled = ($taskResult -notin 'OK','Ignore');
            Remember = ($taskResult -eq 'OK' -and $taskRemember.Checked);
            SaveChanges = ($taskResult -eq 'OK' -or ($SettingsOnly -and $taskResult -eq 'Ignore'));
            MapKey = $(if ($taskResult -eq 'OK') { $taskMap.Text.Trim() } else { '' });
            LawOC = $(if ($taskResult -eq 'OK') { $taskLaw.Text.Trim() } else { '' }) }
    } finally {
        $taskMap.Clear(); $taskLaw.Clear(); $taskForm.Dispose()
    }
}

function Read-RememberedAISettings([string]$Path) {
    if (-not [IO.File]::Exists($Path)) { return }
    Add-Type -AssemblyName System.Security
    try {
        $plain = [Security.Cryptography.ProtectedData]::Unprotect(
            [IO.File]::ReadAllBytes($Path), $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
        $record = [Text.Encoding]::UTF8.GetString($plain) | ConvertFrom-Json -ErrorAction Stop
        if ($record.Version -ne 1 -or $record.Key -isnot [string] -or -not $record.Key -or
            $record.Key -match '[\s\p{Cc}]' -or $record.Model -notmatch '^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,99}$' -or
            $record.Effort -notin 'low','medium','high','xhigh') { throw 'Invalid format' }
        return $record
    } catch {
        Write-Warning '저장한 AI 설정을 열 수 없습니다. AI 시작창에서 다시 입력하고 기억을 선택하세요.'
    } finally {
        if ($plain) { [Array]::Clear($plain, 0, $plain.Length) }
    }
}

function Write-RememberedAISettings([string]$Path, $Settings) {
    if (-not $Settings.Remember) {
        if ([IO.File]::Exists($Path)) { [IO.File]::Delete($Path) }
        return
    }
    Add-Type -AssemblyName System.Security
    $folder = [IO.Path]::GetDirectoryName($Path)
    [void][IO.Directory]::CreateDirectory($folder)
    $temporary = [IO.Path]::Combine($folder, [IO.Path]::GetRandomFileName())
    try {
        $data = @{Version=1; Key=$Settings.Key; Model=$Settings.Model; Effort=$Settings.Effort} | ConvertTo-Json -Compress
        $plain = [Text.Encoding]::UTF8.GetBytes($data)
        $cipher = [Security.Cryptography.ProtectedData]::Protect(
            $plain, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
        [IO.File]::WriteAllBytes($temporary, $cipher)
        if ([IO.File]::Exists($Path)) {
            [IO.File]::Replace($temporary, $Path, [System.Management.Automation.Language.NullString]::Value)
        } else { [IO.File]::Move($temporary, $Path) }
    } catch {
        throw 'AI 설정을 저장하지 못했습니다. Windows 사용자 폴더의 쓰기 권한을 확인하세요.'
    } finally {
        if ($plain) { [Array]::Clear($plain, 0, $plain.Length) }
        if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
    }
}

function Show-AIConfigurationDialog {
    param([string]$Key = '', [string]$Model = '', [string]$Effort = 'high', [bool]$Remember = $false)
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $taskForm = New-Object System.Windows.Forms.Form
    $taskForm.Text = '규모검토 · GPT 높이 근거 조사 / AI 연결'
    $taskForm.ClientSize = New-Object System.Drawing.Size(680, 485)
    $taskForm.StartPosition = 'CenterScreen'
    $taskForm.FormBorderStyle = 'FixedDialog'
    $taskForm.MaximizeBox = $false
    $taskForm.MinimizeBox = $false
    $taskForm.AutoScaleMode = 'Dpi'
    $taskForm.Font = New-Object System.Drawing.Font('Malgun Gothic', 10)
    $taskHint = New-Object System.Windows.Forms.Label
    $taskHint.Name = 'ai-transmission-notice'
    $taskHint.Text = "AI 사용 시 일반 [법규 조회]에서도 GPT 높이 근거 조사를 자동 실행합니다.`r`n공개 대지 위치·기준일·계획명을 OpenAI 웹 검색에 전송하며 API 요금이 발생합니다.`r`n시작 자체는 호출하지 않습니다. [AI 분석]도 별도 유료 호출입니다.`r`n조회 결과는 검토 후보이며 법정 최고높이·적용성을 자동 확정하지 않습니다."
    $taskHint.SetBounds(20, 18, 640, 110)
    $taskKeyLabel = New-Object System.Windows.Forms.Label
    $taskKeyLabel.Text = 'OpenAI API 키'
    $taskKeyLabel.SetBounds(20, 137, 630, 24)
    $taskKey = New-Object System.Windows.Forms.TextBox
    $taskKey.Name = 'openai-key'
    $taskKey.UseSystemPasswordChar = $true
    $taskKey.ShortcutsEnabled = $true
    $taskKey.MaxLength = 1024
    $taskKey.Text = $Key
    $taskKey.SetBounds(20, 165, 640, 28)
    $taskModelLabel = New-Object System.Windows.Forms.Label
    $taskModelLabel.Text = '모델 ID / 사고등급'
    $taskModelLabel.Text = '모델 ID / 사고등급 · 웹 검색을 지원하는 계정 모델'
    $taskModelLabel.SetBounds(20, 205, 640, 24)
    $taskModel = New-Object System.Windows.Forms.TextBox
    $taskModel.Name = 'ai-model'
    $taskModel.MaxLength = 100
    $taskModel.Text = $Model
    $taskModel.SetBounds(20, 235, 470, 28)
    $taskEffort = New-Object System.Windows.Forms.ComboBox
    $taskEffort.Name = 'ai-effort'
    $taskEffort.DropDownStyle = 'DropDownList'
    $taskEffort.Items.AddRange(@('low','medium','high','xhigh'))
    $taskEffort.SelectedItem = if ($Effort -in 'low','medium','high','xhigh') { $Effort } else { 'high' }
    $taskEffort.SetBounds(505, 235, 155, 28)
    $taskRemember = New-Object System.Windows.Forms.CheckBox
    $taskRemember.Name = 'remember-ai-settings'
    $taskRemember.Text = '키·모델·사고등급을 이 계정에 기억 (Windows 암호화)'
    $taskRemember.Checked = $Remember
    $taskRemember.SetBounds(20, 283, 640, 28)
    $taskForget = New-Object System.Windows.Forms.Button
    $taskForget.Name = 'forget-ai-settings'
    $taskForget.Text = '기억 삭제'
    $taskForget.SetBounds(20, 320, 110, 32)
    $taskForget.Add_Click({
        $taskForm.Tag = 'Forget'
        $taskKey.Clear(); $taskModel.Clear(); $taskRemember.Checked = $false
        $taskMessage.Text = '시작 또는 AI 없이 시작을 누르면 기억을 삭제합니다. 취소하면 보존합니다.'
    })
    $taskMessage = New-Object System.Windows.Forms.Label
    $taskMessage.Name = 'ai-validation'
    $taskMessage.SetBounds(20, 361, 640, 45)
    $taskStart = New-Object System.Windows.Forms.Button
    $taskStart.Name = 'start-with-ai'
    $taskStart.Text = 'AI 사용해 시작'
    $taskStart.SetBounds(195, 427, 145, 36)
    $taskStart.Add_Click({
        if (-not $taskKey.Text.Trim() -or $taskKey.Text.Trim() -match '[\s\p{Cc}]' -or $taskModel.Text -notmatch '^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,99}$') {
            $taskMessage.Text = '키 한 개와 사용 가능한 모델 ID를 확인하세요.'
            return
        }
        $taskForm.DialogResult = 'OK'
    })
    $taskSkip = New-Object System.Windows.Forms.Button
    $taskSkip.Name = 'start-without-ai'
    $taskSkip.Text = 'AI 없이 시작'
    $taskSkip.SetBounds(350, 427, 145, 36)
    $taskSkip.DialogResult = 'Ignore'
    $taskCancel = New-Object System.Windows.Forms.Button
    $taskCancel.Name = 'cancel-ai'
    $taskCancel.Text = '취소'
    $taskCancel.SetBounds(510, 427, 150, 36)
    $taskCancel.DialogResult = 'Cancel'
    $taskForm.Controls.AddRange(@($taskHint,$taskKeyLabel,$taskKey,$taskModelLabel,$taskModel,$taskEffort,$taskRemember,$taskForget,$taskMessage,$taskStart,$taskSkip,$taskCancel))
    $taskForm.AcceptButton = $taskStart
    $taskForm.CancelButton = $taskCancel
    $taskForm.Add_Shown({ $taskKey.Focus() })
    try {
        $taskResult = $taskForm.ShowDialog()
        return [PSCustomObject]@{ Cancelled = ($taskResult -notin 'OK','Ignore'); Enabled = ($taskResult -eq 'OK');
            SaveChanges = ($taskResult -eq 'OK' -or ($taskResult -eq 'Ignore' -and $taskForm.Tag -eq 'Forget'));
            Remember = ($taskResult -eq 'OK' -and $taskRemember.Checked);
            Key = $(if ($taskResult -eq 'OK') { $taskKey.Text.Trim() } else { '' });
            Model = $(if ($taskResult -eq 'OK') { $taskModel.Text } else { '' }); Effort = [string]$taskEffort.SelectedItem }
    } finally {
        $taskKey.Clear()
        $taskForm.Dispose()
    }
}

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if ($ChatGPTSubscription -and ($ConfigureAI -or $Offline)) {
    Write-Host 'ChatGPT 구독 시작은 API 설정 또는 오프라인 시작과 함께 사용할 수 없습니다.' -ForegroundColor Yellow
    exit 2
}
$taskAddress = "http://127.0.0.1:$Port"
$taskKeyFile = Join-Path $env:LOCALAPPDATA 'SitePlanningWorkspacePublic/api-keys.dpapi'
$taskAIFile = Join-Path $env:LOCALAPPDATA 'SitePlanningWorkspacePublic/ai-settings.dpapi'
if ($ManageKeys) {
    $saved = Read-RememberedKeys $taskKeyFile
    $inputMap = if ($saved) { $saved.MapKey } else { $env:VWORLD_API_KEY }
    $inputLaw = if ($saved) { $saved.LawOC } else { $env:KOREAN_LAW_MCP_API_KEY }
    $settings = Show-APIConfigurationDialog -Address $taskAddress -MapKey $inputMap -LawOC $inputLaw -Remember $true -SettingsOnly $true
    if ($settings.SaveChanges) { Write-RememberedKeys $taskKeyFile $settings; Write-Host '설정 변경은 다음 서버 시작부터 적용됩니다.' }
    exit 0
}
$taskExisting = $null
try {
    $taskStatus = Invoke-RestMethod -Uri "$taskAddress/api/status" -TimeoutSec 2 -Method Get
    if ($taskStatus.stage -eq 'P10' -and $taskStatus.baseline_id -match '^B1\.' -and $taskStatus.retention -eq 'TRANSIENT_ONLY') {
        $taskExisting = $taskStatus
    }
} catch { }
if ($taskExisting) {
    Write-Host "규모검토 앱이 이미 실행 중입니다: $taskAddress" -ForegroundColor Green
    if ($Offline -or $ConfigureAI -or $ChatGPTSubscription -or $ConfigureLaw) {
        Write-Host '요청한 설정을 기존 서버에 적용하지 않았습니다. 기존 서버 실행 창에서 Ctrl+C로 정상 종료한 뒤 다시 실행하세요.' -ForegroundColor Yellow
        if ($ConfigureAI) { Write-Host 'AI 시작은 기존 일반 서버를 AI 서버로 바꾸지 않습니다. 저장값도 변경하지 않았습니다.' -ForegroundColor Yellow }
        if ($ChatGPTSubscription) { Write-Host 'ChatGPT 구독 연결도 다음 정상 시작부터 적용됩니다. 기존 서버·로그인·저장값은 변경하지 않았습니다.' -ForegroundColor Yellow }
        exit 2
    }
    if ($taskExisting.parcel_viewport_version -ne 'viewport-1') {
        Write-Host '현재 서버는 이전 버전입니다. 자동 지적 기능은 서버 재시작 후 적용됩니다.' -ForegroundColor Yellow
    }
    if (-not $NoBrowser -and -not $CheckOnly) { Start-Process -FilePath "$taskAddress/" }
    exit 0
}
& (Join-Path $PSScriptRoot 'start.ps1') -Port $Port -CheckOnly
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if ($CheckOnly) { exit 0 }
$taskPriorKey = $env:VWORLD_API_KEY
$taskPriorDomain = $env:VWORLD_DOMAIN
$taskPriorAIKey = $env:OPENAI_API_KEY
$taskPriorAIModel = $env:SITE_AI_MODEL
$taskPriorAIEnabled = $env:SITE_AI_ENABLED
$taskPriorAIEffort = $env:SITE_AI_REASONING
$taskPriorHeightResearch = $env:SITE_AI_HEIGHT_RESEARCH_ENABLED
$taskPriorHeightProvider = $env:SITE_HEIGHT_PROVIDER
$taskPriorLawKey = $env:KOREAN_LAW_MCP_API_KEY
$taskPriorLawMode = $env:SITE_LAW_MCP_ENABLED
try {
    # AI is an explicit launcher choice. Remembered GPT credentials never enable
    # paid requests during the ordinary or offline launch path.
    $env:SITE_AI_ENABLED = '0'
    $env:SITE_AI_HEIGHT_RESEARCH_ENABLED = '0'
    $env:SITE_HEIGHT_PROVIDER = $null
    if (-not $Offline) {
        $saved = Read-RememberedKeys $taskKeyFile
        if ($saved -and -not $ConfigureLaw) {
            $taskAPIs = $saved
        } else {
            $inputMap = if ($saved) { $saved.MapKey } else { $env:VWORLD_API_KEY }
            $inputLaw = if ($saved) { $saved.LawOC } else { $env:KOREAN_LAW_MCP_API_KEY }
            $taskAPIs = Show-APIConfigurationDialog -Address $taskAddress -MapKey $inputMap -LawOC $inputLaw -Remember ([bool]$saved)
            if ($taskAPIs.Cancelled) { Write-Host '앱 실행을 취소했습니다.'; exit 0 }
            if ($taskAPIs.SaveChanges -and ($saved -or $taskAPIs.Remember -or [IO.File]::Exists($taskKeyFile))) {
                Write-RememberedKeys $taskKeyFile $taskAPIs
            }
        }
        $env:VWORLD_API_KEY = $taskAPIs.MapKey
        $env:KOREAN_LAW_MCP_API_KEY = $taskAPIs.LawOC
        $env:SITE_LAW_MCP_ENABLED = '1'
        $taskAPIs.MapKey = $null; $taskAPIs.LawOC = $null
    }
    if ($Offline) { $env:VWORLD_API_KEY = $null }
    if ($ChatGPTSubscription) {
        # Use the user's existing ChatGPT login through Codex, without opening
        # the API dialog, reading the API credential store, or making an API fallback.
        $env:OPENAI_API_KEY = $null
        $env:SITE_AI_MODEL = $null
        $env:SITE_AI_REASONING = $null
        $env:SITE_HEIGHT_PROVIDER = 'chatgpt'
        $env:SITE_AI_HEIGHT_RESEARCH_ENABLED = '1'
        Write-Host 'ChatGPT 구독으로 최고높이 근거를 조사합니다. OpenAI API 키 입력은 필요하지 않습니다.' -ForegroundColor Green
        Write-Host '최초 연결 또는 로그인 오류 시 터미널에서 codex login 을 실행하고 ChatGPT 계정으로 로그인하세요.'
        Write-Host '법규 조회 시 공개 대지 위치·기준일·계획명을 전송합니다. 구독 사용 한도가 적용되며 API로 자동 전환하지 않습니다.'
        Write-Host '시작 자체는 모델을 호출하지 않습니다. AI 계획 분석은 이 높이 조사 연결과 별도입니다.'
    }
    if ($ConfigureAI -and -not $Offline) {
        $savedAI = Read-RememberedAISettings $taskAIFile
        $inputAIKey = if ($savedAI) { $savedAI.Key } else { $taskPriorAIKey }
        $inputAIModel = if ($savedAI) { $savedAI.Model } else { $taskPriorAIModel }
        $inputAIEffort = if ($savedAI) { $savedAI.Effort } else { $taskPriorAIEffort }
        $taskAI = Show-AIConfigurationDialog -Key $inputAIKey -Model $inputAIModel -Effort $inputAIEffort -Remember ([bool]$savedAI)
        if ($taskAI.Cancelled) { Write-Host '앱 실행을 취소했습니다.'; exit 0 }
        if ($taskAI.SaveChanges) { Write-RememberedAISettings $taskAIFile $taskAI }
        $env:OPENAI_API_KEY = $taskAI.Key
        $env:SITE_AI_MODEL = $taskAI.Model
        $env:SITE_AI_ENABLED = if ($taskAI.Enabled) { '1' } else { '0' }
        $env:SITE_AI_REASONING = $taskAI.Effort
        $env:SITE_AI_HEIGHT_RESEARCH_ENABLED = if ($taskAI.Enabled) { '1' } else { '0' }
        $env:SITE_HEIGHT_PROVIDER = if ($taskAI.Enabled) { 'openai' } else { $null }
        if ($taskAI.Enabled) {
            Write-Host 'AI 사용: 일반 법규 조회에서 공개 대지 위치·기준일·계획명을 OpenAI 웹 검색에 전송하며 API 요금이 발생합니다.' -ForegroundColor Yellow
        }
        $taskAI.Key = $null
        if ($savedAI) { $savedAI.Key = $null }
        $inputAIKey = $null
    }
    if ($Offline) { $env:SITE_AI_ENABLED = '0' }
    if (-not $env:VWORLD_DOMAIN) { $env:VWORLD_DOMAIN = "http://127.0.0.1:$Port" }
    Write-Host "앱 주소: http://127.0.0.1:$Port · 종료: Ctrl+C"
    Write-Host '지도 키의 허용 도메인과 실행 주소가 같아야 합니다. 키 설정과 실제 연결 성공은 별개입니다.'
    $taskPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
    $taskArguments = @('-m', 'app.local_launcher', '--port', "$Port")
    if (-not $NoBrowser) { $taskArguments += '--open-browser' }
    & $taskPython @taskArguments
    $taskCode = $LASTEXITCODE
} finally {
    $env:VWORLD_API_KEY = $taskPriorKey
    $env:VWORLD_DOMAIN = $taskPriorDomain
    $env:OPENAI_API_KEY = $taskPriorAIKey
    $env:SITE_AI_MODEL = $taskPriorAIModel
    $env:SITE_AI_ENABLED = $taskPriorAIEnabled
    $env:SITE_AI_REASONING = $taskPriorAIEffort
    $env:SITE_AI_HEIGHT_RESEARCH_ENABLED = $taskPriorHeightResearch
    $env:SITE_HEIGHT_PROVIDER = $taskPriorHeightProvider
    $env:KOREAN_LAW_MCP_API_KEY = $taskPriorLawKey
    $env:SITE_LAW_MCP_ENABLED = $taskPriorLawMode
}
exit $taskCode
