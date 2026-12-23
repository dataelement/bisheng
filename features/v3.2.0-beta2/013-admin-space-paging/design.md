# Admin space paging: design

GET /knowledge/space/admin/list accepts optional space_kind (department or normal) and order_by (update_time, create_time or name). Apply tenant-matched binding existence before counting and paging. Omission preserves the mixed list. Deploy backend first. Scope the query by group, sorting and filters. Observe each expanded group end inside the navigation viewport with 300px prefetch.

Ordinary navigation: page and page_size opt department, mine and joined into independent server paging. Without page, preserve the array contract. Apply permission and membership constraints, tenant, pin priority and stable sort before paging. Legacy arrays are reused locally in batches of 50. Search retains the visible cursor and requests navigation metadata to classify hits beyond the first page.

## Navigation performance

Department lists resolve up to 500 same-tenant containers and their permission snapshots together. F048 still evaluates business visibility in groups of 100. The unrestricted super-admin path keeps its existing management-target validation. The unpaged array and paged routes share the same department selection.

Joined pages count the filtered IDs in a window before loading the selected rows. Empty pages use a separate count. An unpaged call or page one always enumerates live personal visibility. The F048 runtime may reuse candidate IDs for subsequent pages of large results (at least 1,000 IDs and 20 page lengths). Each worker keeps at most 64 hints for at most 10 seconds or half the consistency window, whichever is shorter. The deadline does not slide. A different actor, tenant, data scope, resource type, capacity, page size or transient membership cannot reuse the hint. Service accounts and restricted scopes use live enumeration.

A recent-change marker or an unreadable marker forces a fresh enumeration. The business adapter resolves the returned page and F048 checks exact personal visibility on every reused page, including for administrators. An empty page or disagreement triggers fresh enumeration and pagination. Pin order, creator exclusion, department bindings, publication and tenant predicates run on each read. The fast path depends on normal F048 projection markers for grants or revocations outside the page. Out-of-band tuple edits that bypass markers can affect totals or ordering until the next fresh enumeration.

Platform invalidation respects the session, tenant and view. Changing update_time or pin priority can move a row across pages, so the affected group refreshes together. Stable sorts permit a single root page refresh. Keep the full affected result for abnormal filters and legacy arrays. Deep links without a known group retain a conservative refresh.

## Large lists

Client uses separate infinite queries for each navigation group and sort. Both apps request 50 items per group, keeping the server cap at 200. Client uses the authorized total. The home grid renders 24 cards at a time. After the first scroll or keyboard advance, it can fetch one batch ahead. The grid and sidebar use a 300px bottom margin for scroll preloading. An array response is already complete. Desktop home merges the sorted groups and requests the next page of the group with the newest unconsumed time boundary. Equal timestamps at that boundary are deferred because SQL and the home page order equal dates by ID in opposite directions. Search needs all groups for counts. Name sorting needs the active groups for browser collation. Preserve explicit pin order, department precedence and menu-time permission checks. Mutations update loaded pages and refresh the existing query keys.

Platform memoizes merged rows and splits long groups into 32-root blocks. Above 400 roots, only collapsed offscreen blocks may be replaced with a spacer matching the tree row height and gap. Keep the first block and any selected, expanded, focused or open-menu block. Without IntersectionObserver the full loaded list remains mounted. Paging sentinels and sticky headings are outside the blocks.

## Client global search continuation

Use the same query keys, group-specific endpoints, permission filters and server ordering as browsing. The keyword remains a local, case-insensitive literal substring filter on names. The ordinary visible catalog and the management catalog do not implement the same membership rules.

Keep the next position in 50-item units across browsing and search. At offset zero request 50. During an exhaustive name search, use the largest supported batch of 200, 100 or 50 that divides the offset exactly. The API page number is one plus the offset divided by the batch size. Advance by the number of 50-item pages consumed. This also lets a response arriving after search is cleared resume ordinary browsing at the correct offset. No new query cache or API contract is needed.

Keep the existing retry UI for incomplete responses. If a multi-page global search ends with a different number of distinct IDs than the latest total, retry the affected group from page one. This detects count inconsistencies, not every possible concurrent change to a live list.
