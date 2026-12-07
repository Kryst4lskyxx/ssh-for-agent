# Isolate SSH credentials and approval from the agent

A trusted executor holds the SSH credentials, and the agent’s runtime isolates it from those credentials and any authenticated sockets that could grant independent access. The executor permits a defined set of read operations with validated arguments and requires human approval through an independent channel for changes and free-form commands. Each approval expires and can be consumed once for the exact target, operation, and arguments reviewed, so access to the agent’s ordinary shell cannot authorize a change.

Starting with v0.0.4, an installation without this executor also supports fixed reads using credentials the current account already holds. This mode enforces the four read operations inside the client. It relies on the remote login's permissions and cannot restrict how other programs use that account's keys. Only the isolated executor implements write approval.
