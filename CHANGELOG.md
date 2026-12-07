# Changelog

## [Unreleased]

## [0.0.4] - 2026-12-07

- Run fixed reads using existing SSH credentials when the operator service is absent. Managed deployments retain their configured scopes, and all writes require the isolated executor.
- Use a literal SSH shell shortcut with a node supplied by the task and an existing verified known-hosts file.
- Automatically prepare client dependencies on first use, including a checksum-verified uv bootstrap on supported macOS and Linux machines.

## [0.0.3] - 2026-12-07

- Limit file excerpts by byte count and journal reads by entry count. Agent instructions explain how to use remote text as evidence and keep it separate from execution decisions.
- Install the skill from a reviewed Git commit using `npx skills add`.
- Upgrade the operator package alongside the agent skill to use the new excerpt limits.

## [0.0.2] - 2026-12-07

- Request a permitted inspection by SSH alias, or by `user@host` with a key path and optional port directly from chat.
- A one-time operator setup enables macOS launchd or Linux systemd to start a credential-isolated worker on demand. The client automatically discovers the service.
- On-demand requests use verified OpenSSH host keys and operator-defined scopes. Writes retain single-use approval for the captured target and exact arguments. Explicit sockets and existing enrollments remain supported.

## [0.0.1] - 2026-12-07

- Install the SSH skill with `npx skills add`. The bundled client returns JSON Schema v1 results, including the request ID and next action.
- Enroll Linux hosts by OpenSSH alias or by destination and identity file. Enrollment verifies the pinned host key and records the permitted file and service scopes.
- Inspect enrolled files, recent service logs, service status, and root filesystem capacity. Changes and free-form shell commands require expiring, single-use approval in the operator’s terminal.
- Retrieve the outcome by request ID after interruption. If a change may have started, the result directs the agent to inspect the target before retrying.

[Unreleased]: https://github.com/Kryst4lskyxx/ssh-for-agent/compare/v0.0.4...main
[0.0.4]: https://github.com/Kryst4lskyxx/ssh-for-agent/releases/tag/v0.0.4
[0.0.3]: https://github.com/Kryst4lskyxx/ssh-for-agent/releases/tag/v0.0.3
[0.0.2]: https://github.com/Kryst4lskyxx/ssh-for-agent/releases/tag/v0.0.2
[0.0.1]: https://github.com/Kryst4lskyxx/ssh-for-agent/releases/tag/v0.0.1
