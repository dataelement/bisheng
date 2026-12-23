# Admin space paging: tasks

- [x] Admin list filtering, sorting and SQL pagination tests.
- [x] Sidebar and initial selection with independent paging and retry tests.
- [ ] Browser verification with large lists.

Self-check impact: no changes to creation, upload, search or approval self-check paths.

- [x] Ordinary navigation: optional paging, legacy compatibility, three pinned headings, group shortcuts, automatic search paging and tests. Existing unpaged callers retain the same response type.

- [x] Batch department visibility, narrow sidebar refreshes and measure joined continuation costs with fresh permission checks. See [performance and review notes](performance.md).

- [x] Page Client navigation, merge sorted groups, test full search and preserve cached actions.
- [x] Bound Platform root rendering and verify scroll height, last row and selection in isolated Chromium. Full deployed browser acceptance remains separate.
- [x] Check wide hidden-folder scans and compare all three P2 changes against the P1 baseline. See [P2 results](performance-p2.md).

- [x] Adopt 50-item navigation pages and 300px scroll preloading. Compare first load, full traversal and grant changes against the [200-item baseline](performance-50.md).
