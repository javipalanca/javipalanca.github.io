#!/bin/sh
set -eu

main() {
    # Use the standard local install directory even before restarting the shell.
    export PATH="$HOME/.local/bin:$PATH"

    if ! command -v uv >/dev/null 2>&1; then
        printf 'Installing uv...\n'
        installer=$(mktemp)
        trap 'rm -f "$installer"' EXIT

        if command -v curl >/dev/null 2>&1; then
            curl -fsSL https://astral.sh/uv/install.sh -o "$installer"
        elif command -v wget >/dev/null 2>&1; then
            wget -qO "$installer" https://astral.sh/uv/install.sh
        else
            printf 'Install curl or wget and try again.\n' >&2
            exit 1
        fi
        UV_INSTALL_DIR="$HOME/.local/bin" sh "$installer"
    fi

    # Read from the terminal when the script is piped into sh.
    printf 'Project name [my-spade-project]: ' >/dev/tty
    IFS= read -r project </dev/tty
    project=${project:-my-spade-project}

    case "$project" in
        [!a-z]*|*[!a-z0-9-]*|*-)
            printf '%s\n' \
                'Start with a lowercase letter and use only lowercase letters, digits, or hyphens.' \
                'The name must not end with a hyphen.' >&2
            exit 1
            ;;
    esac

    if ! mkdir "./$project"; then
        printf 'Could not create the directory "%s".\n' "$project" >&2
        exit 1
    fi

    cd "./$project"

    vcs=none
    if command -v git >/dev/null 2>&1; then
        vcs=git
    fi

    uv init --app --no-package --python 3.14 --vcs "$vcs" --name "$project"

    cat >> pyproject.toml <<'EOF'

[tool.uv]
link-mode = "copy"
EOF


    cat > .gitignore <<'EOF'
.venv/
__pycache__/
*.py[cod]
EOF

    cat > main.py <<'PYTHON'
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
PYTHON

    printf '# %s\n\n' "$project" > README.md
    cat >> README.md <<'EOF'
A minimal SPADE project with a single agent that prints a greeting and exits.

## Run locally

Requires uv.

    uv sync --locked
    uv run main.py

The example starts an embedded XMPP server. If another local XMPP server
is using the same ports, stop it before running the example.
EOF

    uv add "spade>=4.2.1"
    uv add spade_bdi spade_llm spade_artifact

    printf '\nProject created. To run it:\n'
    printf '  cd %s\n  uv run main.py\n' "$project"
}

main "$@"
