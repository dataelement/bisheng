What this change does: Assistant file operations and the automatically attached code interpreter have localized run titles when they are absent from the user-selected tool catalog. Actual unknown tools keep the deleted-tool title.

Verdict: Ship.

The live assistant successfully read a file but displayed “tool deleted”. The shared run presenter only knew selected catalog entries. The assistant factory always supplies six named file tools, and may attach the code interpreter automatically. Their absence from the selected list is expected.

Reviewed both consumers, PlatformConversationMessages and Client ChatMessages, the shared presenter, the assistant factory's exact file-tool list, and the memory-run exception. The fix uses that bounded set only for tool rows; catalog names still take precedence. Flow/knowledge rows, unknown names, permissions and tool execution are unchanged. Labels live in the existing three-language source and generated artifacts.

Regression first failed eight of nine cases. The nine cases and fifteen existing history cases now pass (24 total). Shared lint/type checking, both application type checks, generated locale checks and i18n checks pass. No new dependency, state, API or visual style.

Not checked here: full browser acceptance. The deployed run-title retest is recorded in the continuation evidence.
