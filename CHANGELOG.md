# Changelog

## [Unreleased]

## [0.0.1] - 2026-12-07

- Install the SSH skill with `npx skills add`. The bundled client returns JSON Schema v1 results, including the request ID and next action.
- Enroll Linux hosts by OpenSSH alias or by destination and identity file. Enrollment verifies the pinned host key and records the permitted file and service scopes.
- Inspect enrolled files, recent service logs, service status, and root filesystem capacity. Changes and free-form shell commands require expiring, single-use approval in the operator’s terminal.
- Retrieve the outcome by request ID after interruption. If a change may have started, the result directs the agent to inspect the target before retrying.

[Unreleased]: https://github.com/Kryst4lskyxx/ssh-for-agent/compare/v0.0.1...main
[0.0.1]: https://github.com/Kryst4lskyxx/ssh-for-agent/releases/tag/v0.0.1
