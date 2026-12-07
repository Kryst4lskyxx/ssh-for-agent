# SSH for agents

[![Release](https://img.shields.io/github/v/release/Kryst4lskyxx/ssh-for-agent?sort=semver)](https://github.com/Kryst4lskyxx/ssh-for-agent/releases)
[![License](https://img.shields.io/github/license/Kryst4lskyxx/ssh-for-agent)](LICENSE)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

Give an agent scoped SSH access to Linux hosts. Scoped file, service, log, and disk inspections run on demand. Changes require a single-use approval in the operator’s terminal. Every agent request returns a versioned JSON result.

## Install the agent skill

Run this in the project where you use your agent, then select your agent when prompted.

```sh
npx skills add Kryst4lskyxx/ssh-for-agent
```

For a non-interactive Codex installation, use `npx skills add Kryst4lskyxx/ssh-for-agent --skill ssh-for-agent -a codex -y`. Add `-g` to install across projects. The skill includes its client launcher and [result schema](ssh_for_agent/result.schema.json). [Skills CLI installation options](https://github.com/vercel-labs/skills#install-a-skill)

The bundled client uses [uv](https://docs.astral.sh/uv/) to run Python 3.10+ and cache its dependency on first use. An existing Python 3.10+ environment with `jsonschema` 4.18–4.x can also run the launcher directly. After one-time machine setup, give the agent an SSH alias or a destination and key path in chat. The OS launches the credential-isolated executor per request. [Operator setup](docs/operator.md)

For example, ask **“Check disk space on my SSH alias `stage`”** or **“Read `/var/log/app/current.log` on `ops@web.example.net` using `~/.ssh/web_ops`.”** For a change, the agent gives you a request ID. Review and approve the exact operation in your operator terminal.

## Contributing

Bug reports, feature requests, and pull requests are welcome. The guide covers reporting problems with synthetic examples and testing changes to the approval boundary. [Contributing guide](CONTRIBUTING.md)

## Releasing (maintainers)

Each release has a Git tag, a GitHub Release, and a changelog entry. Use the tag URL to install a specific version. This command installs `v0.0.2`.

```sh
npx skills add https://github.com/Kryst4lskyxx/ssh-for-agent/tree/v0.0.2
```

[Release procedure](RELEASING.md) · [Changelog](CHANGELOG.md)

## License

This project is licensed under the [Apache License 2.0](LICENSE).
