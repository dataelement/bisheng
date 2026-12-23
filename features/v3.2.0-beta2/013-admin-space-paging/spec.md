# Admin space paging: spec

The admin sidebar uses one scroll area without a shared paging button. Each group requests 50 spaces per page. Start loading the next page within 300px of the group end. Show both headings with three skeleton rows each immediately on initial load. Replace placeholders as data arrives without a minimum wait. Request personal spaces after departments finish or collapse. Keep both group headings accessible in the same scroll area. Search both groups independently. Retain pages on collapse, stop when both groups close and allow retry after errors. Ordinary navigation uses the same interactions for department, created and joined. Preserve its full search field, create action, pinning and sorting. Clicking a bottom-pinned group folds all earlier groups.

Pin the first heading at the top. The second follows its natural position between the bottom edge and the first heading. The entire heading toggles its group except for the independent sort button. A bottom-pinned personal heading opens personal immediately and folds departments. Reopening departments restores the scroll offset. Keep 16px after expanded content and 4px between adjacent folded or stacked sticky headings.

### Navigation performance regression checks

- Department candidates and permission versions use bounded reads. Preserve tenant fences, copy readiness, administrator shortcuts, personal grants and server-side ordering before pagination.
- Scope mutations to the affected sidebar group or root. Keep search, legacy arrays, collapsed groups and abnormal filters consistent.
- Reduce repeated joined enumeration without trusting cached grants. Revocation, new grants, capacity errors, ordering and exact totals must survive paging.

## Large navigation lists

- Client requests 50 spaces per page from the department, mine and joined lists. Render home cards in batches of 24 and preload on scroll within 300px of the current end. Keep legacy arrays, complete search, counts, local ordering, optimistic updates and permission checks.
- Platform bounds the number of mounted root rows as pages accumulate. Preserve selection, open branches, keyboard focus, menus, sticky groups and end-of-list paging.
- A root or folder with only hidden children stays a leaf. Continue until an authorized direct child is found or every candidate is ruled out.

## Client global search

- Preserve 50-item browsing and scroll preload. Reuse loaded pages when searching, including when a user starts after scrolling or clears a search in progress.
- Read missing entries only through the existing group queries. Reduce requests without repeating a prefix, changing permission scope or skipping a suffix. Never present a failed or incomplete group as a complete result.
- Match literal case-insensitive name substrings in all three groups. Keep exact counts, department precedence, pins and local sort order. Further edits to the keyword must reuse complete results until a normal invalidation.
