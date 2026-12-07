# Agent SSH access

An agent uses SSH to inspect or change a remote system under a human’s authority.

## Language

**Target** is the remote host and login account on which an operation is requested.

**SSH alias** is a name in the user’s SSH configuration that identifies a target and its connection settings.

**Identity file** is a local file selected for SSH authentication. The target is specified separately when connecting directly.

**Read operation** is an operation whose purpose and permitted effects are limited to observing the target. It can run without a separate human approval.

**Change** is an operation that alters the target’s files, configuration, or running state. It requires human approval before execution.

**Approval** is a human’s single-use, expiring authorization for the exact operation reviewed on a specific target.

**Operation result** is the response the agent receives for a request, including when the operation could not run.

**Unknown outcome** means execution may have started and the executor lacks enough evidence to establish the result. A change in this state requires inspection before a retry.
