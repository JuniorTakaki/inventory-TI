<#
.SYNOPSIS
    Gera o executável do agente: dist\inventory-agent.exe

.DESCRIPTION
    Rode na raiz do projeto, com o ambiente virtual ativado:
        .\scripts\build-agent.ps1
    O mesmo script é usado pelo GitHub Actions para gerar o executável das releases.
#>
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Invoke-Step([string]$Description, [scriptblock]$Command) {
    Write-Host "==> $Description" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "Falhou: $Description (código $LASTEXITCODE)" }
}

Invoke-Step "Instalando dependências do agente e do PyInstaller" {
    python -m pip install --disable-pip-version-check -q -r requirements-agent.txt -r requirements-build.txt
}

Invoke-Step "Gerando o executável com o PyInstaller" {
    python -m PyInstaller --noconfirm --clean --onefile --console `
        --name inventory-agent `
        --hidden-import wmi `
        agent_entry.py
}

Copy-Item agent.env.example dist\agent.env.example -Force

Invoke-Step "Conferindo a versão do executável" { .\dist\inventory-agent.exe --version }

$size = [math]::Round((Get-Item dist\inventory-agent.exe).Length / 1MB, 1)
Write-Host ""
Write-Host "Pronto: dist\inventory-agent.exe ($size MB)" -ForegroundColor Green
Write-Host "Teste sem enviar nada:  .\dist\inventory-agent.exe --dry-run"
