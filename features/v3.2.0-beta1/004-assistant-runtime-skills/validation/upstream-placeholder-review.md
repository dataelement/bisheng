# Upstream file placeholder hotfix review

What this change does: Commit 8391664fa3 adds the missing workflow assistant placeholder in Chinese, English and Japanese. It changes three translation values; it does not change variable selection, saved node data or runtime execution.

Looks good. Ship.

Checked the path from ensureAssistantRuntimeParameters through Parameter's user_question renderer to the multi-value VarSelectItem. That component uses node.agent.input_files.placeholder when the selection is empty. All three locale objects parse and contain the key; the i18n check passed. After deployment and a hard reload, the real workflow editor showed “选择上游文件变量” and no raw key. The deployment replaces only those three static JSON files; JavaScript and Client remain at 5f7f5d868b.

Not checked: Live Japanese interaction is disabled by the existing runtime setting. Saving and running two assistant nodes remains pending because the environment ran out of disk space; this review does not approve that untested flow.

[Deployment and checks](./evidence/109-frontend-label-placeholder-20261215.json)
