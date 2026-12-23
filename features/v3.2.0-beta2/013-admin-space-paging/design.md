# Admin space paging: design

GET /knowledge/space/admin/list accepts optional space_kind (department or normal) and order_by (update_time, create_time or name). Apply tenant-matched binding existence before counting and paging. Omission preserves the mixed list. Deploy backend first. Scope the query by group, sorting and filters. Observe each expanded group end inside the navigation viewport with 200px prefetch.

Ordinary navigation: page and page_size opt department, mine and joined into independent server paging. Without page, preserve the array contract. Apply permission and membership constraints, tenant, pin priority and stable sort before paging. Legacy arrays are reused locally in batches of 200. Search retains the visible cursor and requests navigation metadata to classify hits beyond the first page.

## Navigation performance

Department lists resolve up to 500 same-tenant containers and their permission snapshots together. F048 still evaluates business visibility in groups of 100. The unrestricted super-admin path keeps its existing management-target validation. The unpaged array and paged routes share the same department selection.

Joined pages count the filtered IDs in a window before loading the selected rows. Empty pages use a separate count. An unpaged call or page one always enumerates live personal visibility. The F048 runtime may reuse candidate IDs for subsequent pages of large results (at least 1,000 IDs and 20 page lengths). Each worker keeps at most 64 hints for at most 10 seconds or half the consistency window, whichever is shorter. The deadline does not slide. A different actor, tenant, data scope, resource type, capacity, page size or transient membership cannot reuse the hint. Service accounts and restricted scopes use live enumeration.

A recent-change marker or an unreadable marker forces a fresh enumeration. The business adapter resolves the returned page and F048 checks exact personal visibility on every reused page, including for administrators. An empty page or disagreement triggers fresh enumeration and pagination. Pin order, creator exclusion, department bindings, publication and tenant predicates run on each read. The fast path depends on normal F048 projection markers for grants or revocations outside the page. Out-of-band tuple edits that bypass markers can affect totals or ordering until the next fresh enumeration.

Platform invalidation respects the session, tenant and view. Changing update_time or pin priority can move a row across pages, so the affected group refreshes together. Stable sorts permit a single root page refresh. Keep the full affected result for abnormal filters and legacy arrays. Deep links without a known group retain a conservative refresh.
