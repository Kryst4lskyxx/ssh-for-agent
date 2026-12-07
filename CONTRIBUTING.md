# Contributing

Open an issue for an unexpected SSH result or a proposed capability. For a bug, include the skill version, operating system, operation, expected result, and a small synthetic example of what happened. Replace hostnames, account names, request IDs, and output with placeholders. Keep credentials, private keys, and executor databases out of issue reports and fixtures. [Open an issue](https://github.com/Kryst4lskyxx/ssh-for-agent/issues/new)

## Sending a pull request

1. Branch from `main`. Keep each pull request focused on one change.
2. For a new operation, describe its remote effects and allowed arguments. Free reads must fit the operator-configured scope. Changes require a single-use human approval bound to the reviewed target and arguments.
3. If the agent-visible response changes, update the JSON Schema and exercise both success and failure through the CLI or executor. Document user-visible changes under **Unreleased** in the [changelog](CHANGELOG.md).
4. Run the checks below and open a pull request against `main`. Include the test results and any platform-specific limits you found.

## Running checks

From the repository root, use a Python 3.10+ virtual environment.

```sh
python -m pip install -e . mypy types-jsonschema
python -m unittest discover -v
python -m mypy ssh_for_agent
```

For changes affecting SSH, permissions, or approvals, run the Linux integration fixture. It provisions a disposable SSH server and separate operator, agent, and remote accounts inside the container.

```sh
docker build -t ssh-for-agent-test -f tests/integration/Dockerfile .
docker run --rm --network none ssh-for-agent-test
```

## Releases and license

Maintainers publish tagged releases using the [release procedure](RELEASING.md). Contributions are licensed under the repository’s [Apache License 2.0](LICENSE).
