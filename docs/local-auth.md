# Connect Meta from the conversation

The agent checks the existing connection first. If an access token is needed, use the method the user selected. The user supplies a Meta token that already has permission for their advertising account. Saving it does not verify its permissions. Call `accounts` or `list_ad_accounts` after saving to check access. Run the CLI examples from the directory containing the installed `SKILL.md`.

| Entry method | Agent action |
| --- | --- |
| Protected field provided by the host | Bind the secret directly to stdin for `sh scripts/kenna.sh connect-meta --token-stdin`. An ordinary question card is for campaign information only. |
| Private entry on a connected Mac | Run `sh scripts/kenna.sh connect-meta --dialog`. The user types into a masked system dialog. |
| Link in the conversation | Call `start_meta_connection` or run `sh scripts/kenna.sh connect-meta --form`, then show the returned link. Open it in a browser on the same computer. The local form expires after five minutes or one successful submission. |
| User explicitly requests an ordinary chat message | Explain once that chat and tool history may retain the value. Use the dedicated `connect_meta_token` tool, or pass the value through real process stdin. For a host with an interactive PTY, the agent can start `connect-meta --token` itself and write to the hidden prompt. Never put a token in shell command text, arguments, or a campaign receipt. |

The agent returns to account selection after connection. A cancelled password dialog pauses authorization. A user who prefers to connect later can continue drafting. The original interactive terminal command remains available for users who prefer it.

Kenna stores the token in the macOS login Keychain or in a private, owner-readable file on other supported POSIX systems. A credential supplied by the host as `KENNA_META_ACCESS_TOKEN` takes precedence. The CLI and optional MCP adapter should run as the same local user with the same `KENNA_STATE_DIR`.

Before creating advertising objects, show the user the proposed account, budget, dates, copy and selected media. A paused plan stays paused. Test-account restrictions still apply when the user connects through chat.
