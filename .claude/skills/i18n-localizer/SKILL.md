---
name: i18n-localizer
description: Internationalize a module by extracting hardcoded Chinese strings, generating translation keys, and updating all three locale files (zh-Hans, en or en-US, ja) in the client or platform app.
---

# i18n Localizer

This skill extracts hardcoded Chinese strings from a React module, replaces them with localized calls, and keeps all three locale files in sync.

## Instructions
1. **Read the Workflow**: Read `resources/INSTRUCTIONS.md`. Its paths and `useLocalize()` calls are the client's.
2. **Read the Conventions for the target app**: `resources/CONVENTIONS.md` for `src/frontend/client/`; `resources/CONVENTIONS_PLATFORM.md` for `src/frontend/platform/` (namespaced files under `public/locales/{en-US,zh-Hans,ja}/`, `useTranslation()`). Where the platform conventions differ from the workflow, follow the platform conventions.
3. **Execute**: Follow the workflow to localize the target module.
