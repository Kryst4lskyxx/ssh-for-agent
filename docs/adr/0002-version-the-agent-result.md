# Version the agent result with JSON Schema

The portable CLI emits one versioned JSON object for each invocation, including validation errors, pending approvals, and interrupted operations. A JSON Schema constrains the combinations of status, next action, and typed operation data, so callers can recover from a lost reply or uncertain change without parsing remote text.
