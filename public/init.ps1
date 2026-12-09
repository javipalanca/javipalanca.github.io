# Usage (PowerShell): irm https://spadeagents.eu/init.ps1 | iex
# The script block keeps its variables and settings out of the caller's session;
# only the PATH change for uv stays, so uv works in the same window.
& {
$ErrorActionPreference = 'Stop'

$uvDir = Join-Path $HOME '.local\bin'
$env:Path = "$uvDir;$env:Path"

if (-not (Get-Command uv -CommandType Application -ErrorAction SilentlyContinue)) {
    Write-Host 'Installing uv...'
    $installer = Join-Path ([System.IO.Path]::GetTempPath()) ("uv-{0}.ps1" -f [guid]::NewGuid())
    $previousInstallDir = $env:UV_INSTALL_DIR
    try {
        $env:UV_INSTALL_DIR = $uvDir
        Invoke-WebRequest -UseBasicParsing 'https://astral.sh/uv/install.ps1' -OutFile $installer
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $installer
        if ($LASTEXITCODE -ne 0) { throw 'uv installation failed.' }
    } finally {
        $env:UV_INSTALL_DIR = $previousInstallDir
        Remove-Item -LiteralPath $installer -ErrorAction SilentlyContinue
    }
}

$uv = (Get-Command uv -CommandType Application).Source

function Invoke-Uv {
    & $uv @args
    if ($LASTEXITCODE -ne 0) { throw "uv failed with exit code $LASTEXITCODE." }
}

$project = Read-Host 'Project name [my-spade-project]'
if ($project -eq '') { $project = 'my-spade-project' }
if ($project -cnotmatch '\A[a-z](?:[a-z0-9-]*[a-z0-9])?\z' -or
    $project -match '\A(?:con|prn|aux|nul|com[0-9]|lpt[0-9])\z') {
    throw 'Choose a name starting with a lowercase letter, using lowercase letters, digits, or hyphens, and ending with a letter or digit. Windows device names are reserved.'
}

$directory = New-Item -ItemType Directory -Path $project
Push-Location -LiteralPath $directory.FullName
try {
    $vcs = 'none'
    if (Get-Command git -CommandType Application -ErrorAction SilentlyContinue) { $vcs = 'git' }

    Invoke-Uv init --app --no-package --python 3.14 --vcs $vcs --name $project

    Add-Content -LiteralPath pyproject.toml -Encoding Ascii -Value @'

[tool.uv]
link-mode = "copy"
'@

    Set-Content -LiteralPath .gitignore -Encoding Ascii -Value @'
.venv/
__pycache__/
*.py[cod]
'@

    Set-Content -LiteralPath main.py -Encoding Ascii -Value @'
import asyncio

import spade
from spade.agent import Agent
from spade.behaviour import OneShotBehaviour


class HelloAgent(Agent):
    def __init__(self, jid, password):
        super().__init__(jid, password)
        self.finished = asyncio.Event()

    class SayHello(OneShotBehaviour):
        async def run(self):
            print(f"Hello from {self.agent.jid}!")
            self.agent.finished.set()

    async def setup(self):
        self.add_behaviour(self.SayHello())


async def main():
    agent = HelloAgent("hello@localhost", "hello-dev")
    await agent.start()
    try:
        await asyncio.wait_for(agent.finished.wait(), timeout=10)
    finally:
        await agent.stop()


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
'@

    Set-Content -LiteralPath README.md -Encoding Ascii -Value @"
# $project

A minimal SPADE project with a single agent that prints a greeting and exits.

## Run locally

Requires uv.

    uv sync --locked
    uv run main.py

The example starts an embedded XMPP server. If another local XMPP server
is using the same ports, stop it before running the example.
"@

    Invoke-Uv add 'spade>=4.2.1' spade_bdi spade_llm spade_artifact
} finally {
    Pop-Location
}

Write-Host ''
Write-Host 'Project created. To run it:'
Write-Host "  cd $project"
$quotedUv = $uv.Replace("'", "''")
Write-Host "  & '$quotedUv' run main.py"
}
