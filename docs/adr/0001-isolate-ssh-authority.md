# Isolate SSH credentials and approval from the agent

A trusted executor holds the SSH credentials, and the agent’s runtime isolates it from those credentials and any authenticated sockets that could grant independent access. The executor permits a defined set of read operations with validated arguments and requires human approval through an independent channel for changes and free-form commands. Each approval expires and can be consumed once for the exact target, operation, and arguments reviewed, so access to the agent’s ordinary shell cannot authorize a change.
