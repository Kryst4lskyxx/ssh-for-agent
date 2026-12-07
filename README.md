# SSH for agents

[![Release](https://img.shields.io/github/v/release/Kryst4lskyxx/ssh-for-agent?sort=semver)](https://github.com/Kryst4lskyxx/ssh-for-agent/releases)
[![License](https://img.shields.io/github/license/Kryst4lskyxx/ssh-for-agent)](LICENSE)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

Give an agent scoped SSH access to Linux hosts. Scoped file, service, log, and disk inspections run on demand. Changes require a single-use approval in the operator’s terminal. Every agent request returns a versioned JSON result.

## Install the agent skill

Choose a release and review its commit on GitHub. To install that exact source, replace `REVIEWED_COMMIT_SHA` with the full commit ID and run this from your agent project. The installer reads from the verified checkout. [Releases](https://github.com/Kryst4lskyxx/ssh-for-agent/releases)

```sh
ssh_skill_commit=REVIEWED_COMMIT_SHA
ssh_skill_source=$(mktemp -d) &&
  git clone --no-checkout https://github.com/Kryst4lskyxx/ssh-for-agent.git "$ssh_skill_source" &&
  git -C "$ssh_skill_source" checkout --detach "$ssh_skill_commit" &&
  test "$(git -C "$ssh_skill_source" rev-parse HEAD)" = "$ssh_skill_commit" &&
  npx skills add "$ssh_skill_source" --skill ssh-for-agent --copy
```

Select your agent when prompted, or append `-a codex -y` for a non-interactive Codex installation. Add `-g` to install across projects. For a one-command install by release tag, use `npx skills add https://github.com/Kryst4lskyxx/ssh-for-agent/tree/v0.0.4`. The skill includes its client launcher and [result schema](ssh_for_agent/result.schema.json). [Skills CLI installation options](https://github.com/vercel-labs/skills#install-a-skill)

Give the agent an existing SSH alias or a destination and key path. On macOS and Linux, the launcher prepares its Python dependencies automatically. With no managed executor installed, fixed file, service, journal, and disk reads use the current account's SSH credentials and its already-trusted hosts. The remote login's permissions determine what it can read.

For operator-defined scopes and human-approved writes, use the isolated executor. It takes precedence over the current account's SSH access. A user who owns a general-purpose key can also use it outside this skill. Run the agent under a separate account when write approval must be enforced across the agent's whole shell. [Operator setup](docs/operator.md)

For example, ask **“Check disk space on my SSH alias `stage`”** or **“Read `/var/log/app/current.log` on `ops@web.example.net` using `~/.ssh/web_ops`.”** For a change, the agent gives you a request ID. Review and approve the exact operation in your operator terminal.

If your shell shortcut supplies a key and login, name the node in the same request, for example **“Use `team-ssh` on `web.example.net` to check disk space.”** Fixed reads use the machine's OpenSSH client and the Linux host's existing `/usr/bin/python3`.

## Contributing

Bug reports, feature requests, and pull requests are welcome. The guide covers reporting problems with synthetic examples and testing changes to the approval boundary. [Contributing guide](CONTRIBUTING.md)

## Releasing (maintainers)

Each release has a Git tag, a GitHub Release, and a changelog entry.

[Release procedure](RELEASING.md) · [Changelog](CHANGELOG.md)

## License

This project is licensed under the [Apache License 2.0](LICENSE).
