What this change does: The client assistant file API now unwraps the normal response envelope for contexts, uploads and current file metadata. Uploads use the existing multipart request method so the browser sends the file bytes and public receipt correctly.

Verdict: Ship.

The live consumer page reproduced `contexts/undefined/attachments`; the context endpoint itself returned a valid `data.context_id`. The request wrapper returns the envelope, while all three assistant file helpers previously promised the inner payload. The upload helper also passed FormData to the JSON method. The platform uses a different request wrapper and is not affected.

Reviewed all callers: ChatInput, app-chat initialization, the shared runtime-context hook and ClientMessageAttachments. The fix stays in their common API helper, adds no state and preserves cancellation, browser scope, public receipt headers and the wrapper's typed error rejection. Current metadata reaches the existing preview cache key without changing file authorization or the preview component.

The updated contract regression first failed 6 of 8 cases. After the fix, all 12 cases across the API, composer and current-file preview suites pass. Client strict type checking passes for 2,101 files; changed-file ESLint and architecture guard pass. App-wide lint still reports six hardcoded-Chinese findings in the unchanged ToolCallDisplay.summary.test.tsx; they are recorded separately rather than suppressed here.

Scope is a correction to F004 AC-34/39/40/41 and the already approved browser upload protocol. No spec, authorization, database or visual contract changes.

Not checked here: the whole browser matrix. Deployment and actual consumer-page retest are recorded separately in the continuation report.
