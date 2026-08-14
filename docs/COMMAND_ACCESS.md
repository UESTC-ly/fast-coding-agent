# Command access

QQCode uses two command-access modes for the Full Agent and its sub-agents.

| Mode | Ordinary allowlist | User approval | Hard safety boundaries |
|---|---|---|---|
| `confirm` (default) | Direct allowlist runs immediately | Required for a valid binary outside the allowlist | Always enforced |
| `full` | Ordinary binary allowlist is relaxed | Not required for valid unlisted binaries | Always enforced |

The direct allowlist covers common repository inspection, test, build, version-control
and file-operation binaries. The `confirm` mode is intended for normal interactive use;
an approval prompt displays the exact argv and defaults to rejection.

`full` means broad command access inside the disposable workspace. It does not mean
unrestricted host access or root access. `PathGuard`, the shadow workspace, write quotas,
and sanitized environment remain active. When the caller configures the verified OS
isolation backend, that isolation is applied to every model-triggered command. The
following command classes are hard-blocked in both modes:

- network and remote-execution tools such as `curl`, `ssh`, `scp`, and `docker`;
- shell interpreters such as `sh`, `bash`, `zsh`, `powershell`, and `pwsh`;
- destructive command forms such as `rm -rf`;
- remote or history-changing Git operations such as `push`, `fetch`, `pull`, and `clone`.

## CLI and REPL

Use the one-shot option:

```bash
qqcodecli --task "..." --repo . --access confirm
qqcodecli --task "..." --repo . --access full
```

In the interactive REPL, switch modes with `/access confirm` or `/access full`.
`/status` shows the active command-access mode. The mode is passed through routing,
FastPath escalation, Full Agent, and sub-agent execution.

## Product comparison

Mature coding agents generally use the same layered model: least privilege by default,
approval at the tool or command boundary, explicit unattended modes, and a separate
sandbox boundary. A broad-access mode is normally still constrained by workspace and
dangerous-operation controls. QQCode follows that pattern rather than treating `full`
as a bypass for the operating system.
