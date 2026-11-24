# Use Kenna with your agent

Kenna runs on the user's computer. On macOS or Linux, the agent can run `sh scripts/kenna.sh setup` from the project root to check Python and the IANA time zone database and install missing runtime components. Plugin installation requires the host's CLI. The local execution environment also needs network access to Meta for live operations.

## Install the local plugin

Run the command for your host from the project root.

| Host | Install command | After installation |
| --- | --- | --- |
| Claude Code | `sh scripts/kenna.sh install claude` | Open a new session and check that the Kenna skill and CLI are available. |
| Codex | `sh scripts/kenna.sh install codex` | Open a new session and check that the Kenna skill and CLI are available. |
| Muse Code | `sh scripts/kenna.sh install muse` | Check local execution and credential access. The installer still needs testing in Muse. |

The default installation includes the skill and local CLI. To register MCP tools over stdio as well, add `--with-mcp`, for example `sh scripts/kenna.sh install codex --with-mcp`. For an offline installation that uses simulated data, use `sh scripts/kenna.sh install codex --demo`. This also enables MCP and locks the tools to demo mode.

The installer copies the runtime, plugin manifests, and skill into `kenna-ads/marketplace` under the user's data directory, then runs the host's install command. The default data directory is `~/.local/share`. Use `XDG_DATA_HOME` to change the data root or `--marketplace-dir PATH` to choose the marketplace directory directly. Use `--build-only` to prepare the package without installing it in the host.

The default runtime connects to Meta with the user's own credentials. On first use, the agent guides the user through [connecting an account](local-auth.md).

## Run the CLI directly

An agent that can read the skill and execute local commands can run `sh scripts/kenna.sh` with the relevant CLI subcommand. When a suitable Python runtime is already available, it can call `kenna_agent.py` directly. The agent assembles the campaign specification from the conversation and passes JSON on stdin. See the [input and tool reference](../skills/launch-meta-ads/input.md).

Check `connection`, list `accounts`, and read `assets` for the selected account. Read `reference` if the user wants to reuse campaign settings. Resolve the user's selected media, then call `validate-campaign` and `prepare-campaign`. After approval, call `stage`. Keep a paused plan paused. For a plan approved for live delivery, call `activate`, then `status --refresh` to read its state. The CLI saves a JSON receipt. CLI and MCP share receipts when both run as the same system user with the same `KENNA_STATE_DIR`.

With MCP enabled, use `tools/list` to discover the available tools. They cover interactive questions, connecting Meta, reading accounts and assets, uploading selected media, validating and preparing campaigns, staging and activating approved plans, and reading launch status. A host may prefix tool names.

## Host requirements

The host must grant access to the installed files, local execution and the network. An agent confined to remote HTTPS tools needs a separate way to invoke the local runtime. Kenna ships the local CLI and stdio MCP adapter. The host manages user approval and tool permissions. Offline tests exercise the local workflow; each host and real Meta account still needs its own integration check.

## Uninstall

Use the command for the host where you installed the plugin.

- Claude Code: `claude plugin uninstall kenna-ads@kenna-ads-local`
- Codex: `codex plugin remove kenna-ads@kenna-ads-local`
- Muse Code: `muse plugins remove kenna-ads`

Receipts and credentials live outside the plugin code directory. Keep the original receipt when recovering an interrupted launch.

## Host documentation

- [Claude Code plugin marketplaces](https://code.claude.com/docs/en/plugin-marketplaces)
- [OpenAI plugin packaging and local installation](https://developers.openai.com/plugins/build/plugins)
- [Muse Code plugin compatibility](https://meta-models.github.io/muse-code-sdk/next/guides/plugins/concepts/compatibility/)
