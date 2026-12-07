# Operator setup

Use a macOS or Linux operator account and a separate, unprivileged local OS account for the agent. Run the agent runtime and its shell under the agent account. The broker authenticates that UID using Unix socket peer credentials and refuses UID 0 or its own UID as the agent. The human configures access and reviews changes as the operator.

Keep the operator's installation, SSH identities, SSH agent sockets, terminal, home directory, state, and any alternative credentials for these hosts outside the agent account's control. Account separation assumes the agent cannot elevate to the operator, edit their startup files, access a privileged container daemon, or reach an authenticated SSH control socket. Choose remote credentials with permissions appropriate to the work.

## Install the agent skill

From the agent account, install the reviewed commit into the project that will use the skill. Follow the checkout and `npx skills add` commands in the [installation guide](../README.md#install-the-agent-skill).

Select the coding agent at the prompt. Add `-g` for installation across projects. The agent invokes `scripts/run-safe-ssh` inside the installed skill. It reuses a compatible Python environment or uv. On x86-64 and ARM64 macOS and Linux, it can also download a pinned uv archive over HTTPS, check its SHA-256 digest, and cache the runtime under the current account. A cold bootstrap requires network access. [uv releases](https://github.com/astral-sh/uv/releases)

## Fixed reads with an existing SSH login

On a machine without an executor, the client uses the caller's declarative OpenSSH aliases and host keys in `~/.ssh/known_hosts`. A direct destination takes the path to a private identity owned by that account. For an alias with no matching identity file, an existing SSH agent can provide the login key. The same four fixed operations, argument checks, host-key verification, timeouts, and output limits apply. The caller's remote filesystem and service permissions govern reads. Read receipts are held in a private per-UID directory under the OS temporary directory, subject to OS cleanup.

Existing-account file reads resolve the named path and open a regular file. This allows a deployment path to point to its current release. Managed file reads require every component under the configured scope to be free of symlinks.

Requests to an explicitly configured socket or a provisioned on-demand executor use that route exclusively. A stopped or inaccessible configured service returns an error. Changes require the isolated setup below. The client never enables a system service as part of first use.

Fixed reads also recognize a literal top-level shell declaration such as `alias team-ssh='ssh -i ~/.ssh/team -l ops'`. Supply `--host NODE` when the shortcut leaves the destination to its caller. The reader accepts static `-i`, `-l`, and optional `-p` settings and an optional fixed hostname. It parses the declaration as data. Dynamic functions and extra SSH options are unsupported. For a previously verified trust file at a custom location, set `SSH_FOR_AGENT_READ_KNOWN_HOSTS` to its absolute path for that read.

After a successful account read with a custom trust file, the private read history remembers the path for that connection. Later reads check the standard file first. If it has no pin, they can use the remembered file for the same resolved host and port. Removing or revoking the pin blocks future authentication through that file. Clearing the temporary read state also clears these references.

## Install the operator executor

In the **operator account**, use a clean checkout of the same reviewed commit, protected from writes by the agent. Confirm `git rev-parse HEAD` matches the full SHA you selected. Install with Python 3.10+ and OpenSSH available at `/usr/bin/ssh` and `/usr/bin/ssh-keygen`.

```sh
python3 -m venv ~/.venvs/ssh-for-agent
~/.venvs/ssh-for-agent/bin/pip install .
export PATH="$HOME/.venvs/ssh-for-agent/bin:$PATH"
```

To upgrade an existing setup, install the new skill and run the same `pip install .` command from the reviewed checkout in the operator's existing environment. On-demand workers load the new version on their next connection. Restart a manually served broker to load it. File and journal excerpt limits require executor v0.0.3 or later.

## Enable on-demand access once

From the SSH credential owner’s terminal, run the following **as the operator**, substituting the actual separate account that runs the agent. Setup asks for administrative permission to install the OS service definition. It uses launchd on macOS and systemd on Linux.

```sh
safe-ssh-operator setup --agent-user sshagent \
  --root /var/log/app --service app.service
```

The OS owns the listener and starts an isolated worker when a request arrives. The client finds it using the agent account’s UID. On a new chat, give the agent an OpenSSH alias such as `stage`, or a destination such as `ops@web.example.net` together with a literal identity path such as `~/.ssh/web_ops`. Direct requests also accept a nonstandard port. On-demand workers read keys and SSH configuration in the operator account. Use batch-accessible keys. A system service normally has no access to a desktop session’s unlocked SSH agent.

Setup delegates the supplied read roots and service names **across the hosts and remote logins accessible with the selected keys and host trust file**. Limit this delegation with `--identity-dir /absolute/key/directory` and `--known-hosts /absolute/trusted_hosts` for installations that should reach only a subset. The defaults are the operator’s `~/.ssh` and `~/.ssh/known_hosts`. With no roots or services, the free inspection is disk usage. Keep an independent state directory per agent when provisioning multiple agent accounts.

The operator must already trust the host’s public key under the resolved hostname (or `[hostname]:port` for nonstandard ports). Hashed OpenSSH entries work. If a host is new, verify and add its public host key through your usual SSH trust process. A missing, changed, or revoked key blocks the operation. On-demand aliases use declarative `Host` entries and static `Include` files in the operator’s user SSH config. They honor the login, hostname, port, and identity files. A config containing `Match` returns `unsupported_alias_match`; supply `user@host` and a key path in that case. Jump hosts, CA-only host entries, and interactive authentication are outside this transport’s supported connection forms.

For writes, run `safe-ssh-operator decide REQUEST_ID` in your own terminal. It shows the resolved target, account, pinned host fingerprint, identity paths and exact arguments before asking for a single-use decision. A status lookup in the chat retrieves the result. The operator’s private state holds the connection snapshot for that request.

When upgrading a state that already contains enrollments, on-demand requests must also fit every enrolled scope for the same remote login. This preserves narrower grants across alternate hostnames and host-key rotations. To give the on-demand service an independent policy, pass a fresh `--state DIRECTORY` before both `setup` and `decide`.

## Optional enrollment for fixed profiles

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

## Optional manually served broker

For existing sessions that use an explicit socket and enrolled profiles, create a traversable socket directory owned by the operator. The resolved directory must prevent writes by other accounts. This example uses an existing unprivileged account named `sshagent`.

```sh
socket_dir="/tmp/safe-ssh-$USER"
mkdir -m 0755 "$socket_dir"
safe-ssh-operator serve --agent-user sshagent --socket "$socket_dir/agent.sock"
```

Give the agent the absolute socket path and enrolled target names. Under the agent account, set `SSH_FOR_AGENT_SOCKET` to that path. Use the installed client to confirm connectivity. For a project-local Codex install, run `uv run --no-project --script .agents/skills/ssh-for-agent/scripts/safe-ssh request stage disk_usage '{}'` from the project root. The broker listens locally and checks the connecting UID. Leave it running for requests and status queries.

For a change, open a separate terminal as the operator and run `safe-ssh-operator decide REQUEST_ID`. Check the resolved host, account, port, pinned key fingerprint, operation, and full arguments displayed on the controlling terminal. Type the indicated approval or denial, including the ID. The decision expires after five minutes. Approval immediately dispatches the reviewed request, and the executor saves the result for the agent to retrieve. The pending record and immutable enrollment bind the approval to what you reviewed.

The operator's state defaults to `~/.ssh-for-agent` (mode 0700). `--state DIRECTORY` before the subcommand selects a separate private state. Keep the same state for enrollment, serving, and decisions. Enrollment names cannot be overwritten. For replacement or key rotation, enroll a fresh name. To retire the old access, stop serving that state or revoke the old remote credential.

## Limits and recovery

- File and journal output are capped at 16 KiB. File reads accept an optional `max_bytes` (1–16384, default 16384). Journal reads accept an optional `entries` (1–100, default 100) for the selected unit. Journal output can come from third-party input to that service. Approved commands retain up to 16 KiB per stream. Text uses UTF-8 with replacement for undecodable bytes.
- Linux socket activation and the manually served broker allow eight concurrent requests. On macOS, launchd schedules the on-demand workers. SSH connection setup has an eight-second timeout and each execution has a 30-second limit. Disconnecting the client does not guarantee a remote process stopped.
- The operator's private SQLite database contains request arguments and captured output. On new requests it prunes records older than 24 hours. Up to 4,096 requests can be retained at once. Status and replay detection are available while a record is retained. Treat the state and any backups as sensitive.
- The executor records an approval claim before starting SSH. After interruption, look up the original ID. Inspect the remote state before proposing another change. A nonzero shell exit may follow partial changes.
