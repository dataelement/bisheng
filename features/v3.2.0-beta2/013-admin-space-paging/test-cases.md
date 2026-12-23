# Admin space paging: test-cases

1. Use 51 spaces per group. Verify department page 2 precedes personal page 1. At exactly 50 there is no next page.
2. Collapse departments before page 2. Verify personal opens immediately. Close both, then reopen; no duplicate first page.
3. Fail personal page 2. Keep page 1, then retry only page 2.
4. Search, sort and filter abnormal spaces. Switch tenant and verify rows from the previous tenant disappear.

Ordinary view: check three immediate skeletons, then two bottom pins, one bottom pin and three top pins. Click joined from the bottom to fold the earlier groups. Verify that pinned spaces lead their own section, actions do not fold it and page 2 is requested only at the threshold. Repeat with legacy array responses and confirm no second download.

Navigation performance cases

1. Read 501 department rows plus a missing ID, wrong type and foreign tenant. Verify 500 + 1 snapshot keys, bounded F048 checks, restricted and unrestricted administrators, copy readiness and denial propagation.
2. Read joined pages with pins. Revoke a page-two item, grant it back and request an empty page. Verify exact order and total. Change actor, tenant, transient departments, consistency marker, data scope and expiry independently.
3. Load three department pages and one each for created and joined. Create a root folder in a created space and pin a department space. Verify one and three page reads respectively. Check stable sorts, a nested deletion, search, legacy arrays and filtered management catalogs separately.
4. Load 51 joined spaces in Client. Check the full badge count, 24 initial cards and no page two until needed. Search for a name on page two. Check duplicate IDs, timestamp ties, legacy arrays and both successful and organization-denied exits.
5. Load 600 Platform roots. Keep a distant selection and focused block mounted, then blur the block offscreen. In Chromium scroll 1,200 roots to the end and select root 600.
6. Seed 1,000 direct folders. Check front, middle, last and denied cases. Revoke the last item across two parents. Assert no duplicate permission targets, at most 100 decisions per batch and a complete scan on denial.
7. With 100 Client rows, fire the grid's 300px observer twice. Expect exactly one second page and no third page. On Platform, move from 370px to 250px to 100px above the group end. Check that only the approaching group loads one page.
8. Compare all 201 joined IDs across 50- and 200-item pages. Preserve pin priority and exclude foreign tenants, creator-owned and department spaces. Revoke the first item on page two at page size 50 and verify replacement, regrant and total.
9. Start a Client search at 0, 150 and 250 loaded rows. Compare the full ordered sequence against 1,001 authorized spaces. Verify no overlapping reads, the last partial page and a return to 50-item browsing after a 200-item batch.
10. Change the keyword while the last group is loading. Include mixed case, spaces and literal percent and underscore characters. Verify no premature empty state, matching counts in every tab and no additional reads after completion.
11. Revoke an item in an already loaded prefix. If the distinct ID count disagrees with the latest total, hide the inconsistent result, retry only that group and verify the revoked item stays absent. Reject a short page that would skip later records.
