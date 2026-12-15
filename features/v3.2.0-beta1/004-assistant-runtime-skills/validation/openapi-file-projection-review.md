What this change does: Workflow assistant completion events already contain authorized file descriptors. The v2 workflow event projection now preserves them in `output_schema.files`. Text events keep their existing null file field.

Looks good. Ship.

Checked the agent's `StreamMsgOverData.files`, the Redis/chat event, the only caller of `convert_chat_response_to_workflow_event`, and the existing workflow output schema. The change adds one field assignment, no database access or shared state. Download authorization still checks the workflow grant, service-account identity, end user and live parent session.

The regression failed before the fix (1 failed / 1 passed). After the fix, both new cases and four existing workflow runtime cases pass (6 passed). Ruff and architecture guard pass. Scope is a correction to the already accepted F004 AC-65, within the existing SDD feature; no new API shape, permission policy or database migration.

Deployment acceptance: 727bae96af now passes real v2 Worker file delivery, cross-node bytes/Range, other service-account and end-user denials, and revocation after bounded owner-service session deletion. See [live receipt](./evidence/109-native-continuation-workflow-openapi-20261214.json).

Not checked: the complete feature/browser/evaluation matrix. Existing Calc, answer quality and real DM8 execution retain the user's agreed deferral.
