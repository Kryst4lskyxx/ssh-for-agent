# Operator setup

Use a macOS or Linux operator account and a separate, unprivileged local OS account for the agent. Run the agent runtime and its shell under the agent account. The broker authenticates that UID using Unix socket peer credentials and refuses UID 0 or its own UID as the agent. The human runs enrollment, the broker, and decisions as the operator.

Keep the operator's installation, SSH identities, SSH agent sockets, terminal, home directory, state, and any alternative credentials for these hosts outside the agent account's control. Account separation assumes the agent cannot elevate to the operator, edit their startup files, access a privileged container daemon, or reach an authenticated SSH control socket. Choose remote credentials with permissions appropriate to the work.

## Install the agent skill

From the agent account, run this in the project that will use the skill.

```sh
npx skills add Kryst4lskyxx/ssh-for-agent
```

Select the coding agent at the prompt. Add `-g` for installation across projects. The installer includes the client, its JSON Schema, and the skill instructions. Run the bundled client with `uv run --no-project --script /path/to/installed/ssh-for-agent/scripts/safe-ssh` followed by its arguments. With Python 3.10+ and `jsonschema>=4.18,<5` already installed, `python3 /path/to/installed/ssh-for-agent/scripts/safe-ssh` also works.

## Install the operator executor

In the **operator account**, use a trusted checkout protected from writes by the agent. Install with Python 3.10+ and OpenSSH available at `/usr/bin/ssh` and `/usr/bin/ssh-keygen`.

```sh
python3 -m venv ~/.venvs/ssh-for-agent
~/.venvs/ssh-for-agent/bin/pip install .
export PATH="$HOME/.venvs/ssh-for-agent/bin:$PATH"
```

## Enroll a target

Obtain the server's public host key from its administrator, console, or another independently verified source. Both commands below use the contents of that public key file. The identity path refers to the operator's private login key. It must be an operator-owned regular file with owner-only permissions.

```sh
safe-ssh-operator enroll stage --alias staging-web \
  --host-key "$(cat staging_host_ed25519.pub)" \
  --root /var/log/app --service app.service

safe-ssh-operator enroll backup --destination ops@backup.example.net \
  --port 22 --identity ~/.ssh/backup_ops \
  --host-key "$(cat backup_host_ed25519.pub)" --root /srv/backup/reports
```

For an alias, enrollment resolves the operator's trusted OpenSSH configuration once using `ssh -G` and saves the host, port, login, and existing identity files. Both enrollment forms open a pinned SSH connection and run the shell’s no-op command before saving the profile. The receipt includes the resolved account, host-key fingerprint, file roots, and services. Connections use the saved profile with batch authentication. Passphrase-protected keys can use the operator's private SSH agent when unlocked. v1 supports direct connections and concrete identity paths. An alias that depends on a jump host or proxy command is rejected. Other alias options, including custom identity-agent selection, are outside the saved profile. [OpenSSH client configuration](https://man.openbsd.org/ssh_config)

Repeat `--root` and `--service` for additional scopes. File reads descend from a named directory without following symlinks and require a regular file. Enroll ordinary data directories whose contents are intended for disclosure, including any hard links and mounted subtrees. Use the physical path for a symlinked log directory. An empty scope still permits root filesystem capacity inspection. The same named service list covers reads and approval-gated restarts.

Linux file and disk inspection uses `/usr/bin/python3` (3.8+) and file inspection uses mounted procfs. Journal and service operations also require systemd and its client utilities. The executor returns `unsupported_operation` when the required runtime or service manager is unavailable. Approved shell commands run under the enrolled remote login using `/bin/sh`. Review the effects of any programs or scripts they call.

## Start the broker and review changes

As the operator, create a traversable socket directory owned by the operator. The resolved directory must prevent writes by other accounts. This example uses an existing unprivileged account named `sshagent`.

```sh
socket_dir="/tmp/safe-ssh-$USER"
mkdir -m 0755 "$socket_dir"
safe-ssh-operator serve --agent-user sshagent --socket "$socket_dir/agent.sock"
```

Give the agent the absolute socket path and enrolled target names. Under the agent account, set `SSH_FOR_AGENT_SOCKET` to that path. Use the installed client to confirm connectivity. For a project-local Codex install, run `uv run --no-project --script .agents/skills/ssh-for-agent/scripts/safe-ssh request stage disk_usage '{}'` from the project root. The broker listens locally and checks the connecting UID. Leave it running for requests and status queries.

For a change, open a separate terminal as the operator and run `safe-ssh-operator decide REQUEST_ID`. Check the resolved host, account, port, pinned key fingerprint, operation, and full arguments displayed on the controlling terminal. Type the indicated approval or denial, including the ID. The decision expires after five minutes. Approval immediately dispatches the reviewed request, and the executor saves the result for the agent to retrieve. The pending record and immutable enrollment bind the approval to what you reviewed.

The operator's state defaults to `~/.ssh-for-agent` (mode 0700). `--state DIRECTORY` before the subcommand selects a separate private state. Keep the same state for enrollment, serving, and decisions. Enrollment names cannot be overwritten. For replacement or key rotation, enroll a fresh name. To retire the old access, stop serving that state or revoke the old remote credential.

## Limits and recovery

- File content and journal output are capped at 16 KiB. Journal reads request the last 100 entries. Approved commands retain up to 16 KiB per stream. Text uses UTF-8 with replacement for undecodable bytes.
- The executor allows eight concurrent client requests. SSH connection setup has an eight-second timeout and each execution has a 30-second limit. Disconnecting the client does not guarantee a remote process stopped.
- The operator's private SQLite database contains request arguments and captured output. On new requests it prunes records older than 24 hours. Up to 4,096 requests can be retained at once. Status and replay detection are available while a record is retained. Treat the state and any backups as sensitive.
- The executor records an approval claim before starting SSH. After interruption, look up the original ID. Inspect the remote state before proposing another change. A nonzero shell exit may follow partial changes.
