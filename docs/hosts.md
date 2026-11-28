# Use Kenna with your agent

## Install the skill

Run this command from any directory on the computer where your agent will run Kenna. It installs the skill for Codex and Claude Code across the user's projects.

```sh
npx --yes skills add splashlab-ai/kenna-ads --skill launch-meta-ads -a codex claude-code -g -y
```

For a single host, keep only `codex` or `claude-code` after `-a`. The installer needs Git, Node.js 22.20 or later with npm/npx, and access to GitHub and the npm registry. A private GitHub repository also requires the user's Git credentials. On macOS and Linux, the included launcher checks Python 3.10+ and IANA time zone data on first use. It can download missing components with `uv` or `curl`. [Skills CLI](https://github.com/vercel-labs/skills)

| Host | Default global skill path |
| --- | --- |
| Codex | `~/.agents/skills/launch-meta-ads/` |
| Claude Code | `~/.claude/skills/launch-meta-ads/` |

Ask your agent to run the Kenna Ads offline demo. It should find the installed `SKILL.md` and run the included launcher. With the default Codex path, run the following command.

```sh
sh "$HOME/.agents/skills/launch-meta-ads/scripts/kenna.sh" demo
```

The demo uses simulated data. For a real campaign, ask the agent to advertise your product and [connect your Meta account](local-auth.md) when prompted. The host needs local execution, access to your selected files, and network access to Meta. Kenna sends the ad requests from your computer.

## ChatGPT dot and Muse

In the ChatGPT desktop app on the computer you want to use, open your dot's profile. Under **Computers**, select **Your computer → Allow access** and confirm. Keep the app open and the computer online. [Connect your computer to dot](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot)

Give your dot this instruction.

> On my connected computer, use the skills CLI to install `launch-meta-ads` from `splashlab-ai/kenna-ads` globally with the `codex` agent target. Read `~/.agents/skills/launch-meta-ads/SKILL.md`, run its offline demo, and help me plan a Meta ad.

The `codex` target gives the dot a specific local directory to read. A Muse session with local shell and file access can use the same explicit path. Kenna's live ad creation flow still needs end-to-end verification in dot and Muse.

## Optional plugin and MCP installation

The standalone skill already includes the CLI. If your host also needs named MCP tools over stdio, use the existing plugin installer from a source checkout with the host CLI available.

| Host | Command from the checkout root |
| --- | --- |
| Claude Code | `sh scripts/kenna.sh install claude --with-mcp` |
| Codex | `sh scripts/kenna.sh install codex --with-mcp` |
| Muse Code | `sh scripts/kenna.sh install muse --with-mcp` (host integration unverified) |

Omit `--with-mcp` for the legacy skill-and-CLI plugin. Use `--demo` for an offline plugin pinned to simulated data. The installer uses `~/.local/share/kenna-ads/marketplace` by default. Set `XDG_DATA_HOME` to change the data root or pass `--marketplace-dir PATH`. Use `--build-only` to prepare the package without installing it in a host. Open a new session after installing a plugin.

## Run the CLI directly

Resolve `scripts/kenna.sh` from the directory containing the installed `SKILL.md`. The launcher accepts all CLI subcommands. The Python entry point is `scripts/kenna_agent.py` in that directory.

The agent builds the campaign spec from your conversation and passes JSON on stdin. It checks `connection`, reads `accounts` and `assets`, and resolves selected media. It validates and prepares the plan before asking you to approve creation. It calls `stage` to create paused objects and `activate` only for an approved live plan, then reads `status --refresh` to verify the result. CLI and optional MCP share receipts when both run as the same system user with the same `KENNA_STATE_DIR`. [Input and tool reference](../skills/launch-meta-ads/input.md)

## Uninstall

Run this command to remove the global skill from Codex and Claude Code.

```sh
npx --yes skills remove launch-meta-ads -a codex claude-code -g -y
```

If you used the plugin installer instead, use the uninstall command for your host.

- Claude Code: `claude plugin uninstall kenna-ads@kenna-ads-local`
- Codex: `codex plugin remove kenna-ads@kenna-ads-local`
- Muse Code: `muse plugins remove kenna-ads`

Receipts and credentials live outside the installed skill. Keep the original receipt when recovering an interrupted launch.
