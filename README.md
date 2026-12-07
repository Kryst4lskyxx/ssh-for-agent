# SSH for agents

Give an agent scoped SSH access to Linux hosts. Enrolled file, service, log, and disk inspections run immediately. Changes require a single-use approval in the operator’s terminal. Every agent request returns a versioned JSON result.

## Install the agent skill

Run this in the project where you use your agent, then select your agent when prompted.

```sh
npx skills add Kryst4lskyxx/ssh-for-agent
```

For a non-interactive Codex installation, use `npx skills add Kryst4lskyxx/ssh-for-agent --skill ssh-for-agent -a codex -y`. Add `-g` to install across projects. The skill includes its client launcher and [result schema](ssh_for_agent/result.schema.json). [Skills CLI installation options](https://github.com/vercel-labs/skills#install-a-skill)

The bundled client uses [uv](https://docs.astral.sh/uv/) to run Python 3.10+ and cache its dependency on first use. An existing Python 3.10+ environment with `jsonschema` 4.18–4.x can also run the launcher directly. The human operator sets up the separate executor, enrolls a target, and supplies the socket path. [Operator setup](docs/operator.md)
