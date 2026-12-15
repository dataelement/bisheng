# Assistant stop and node-log display review

What this change does: The Platform Stop controls mark running tool cards interrupted before sending the stop request. A late tool-error end frame therefore keeps the interrupted mark. Single-node debug logs also retain the runtime tool key when the selected-tool catalog has no label, matching the existing canvas log behavior.

Looks good. Ship.

Traced both Platform Stop controls, the existing message-store close operation, shared assistant stream reconciliation and the final run-card renderer. The Client already marks pending messages through stopAppMessages and is unchanged. Completed tool cards remain completed; the existing store tests cover this boundary. The new component test reproduces the actual Stop click followed by the late error frame: it failed before the fix and passes afterward. All four targeted tests, affected-file ESLint, 1,570-file Platform type checking and architecture checks pass.

The change does not alter backend cancellation, model calls, execution leases, permissions or attachment authorization. The real pre-fix cancellation already ended with outcome=cancelled, no active run and no published files; the defect was its success-looking card. No style or new translation was introduced.

Live follow-up passed on 7781245192: Stop during real code execution ended cancelled, restored Send, displayed the interrupted label and published no file. The single-node automatic code-tool title was also visible after a real execution. See [stop/heartbeat evidence](./evidence/109-stop-and-heartbeat-20261215.json) and [node evidence](./evidence/109-node-title-and-default-model-20261215.json). Full Feature acceptance remains separate.
