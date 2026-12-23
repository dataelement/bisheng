# Admin space paging: test-cases

1. Use 201 spaces per group. Verify department page 2 precedes personal page 1. At exactly 200 there is no next page.
2. Collapse departments before page 2. Verify personal opens immediately. Close both, then reopen; no duplicate first page.
3. Fail personal page 2. Keep page 1, then retry only page 2.
4. Search, sort and filter abnormal spaces. Switch tenant and verify rows from the previous tenant disappear.

Ordinary view: check three immediate skeletons, then two bottom pins, one bottom pin and three top pins. Click joined from the bottom to fold the earlier groups. Verify that pinned spaces lead their own section, actions do not fold it and page 2 is requested only at the threshold. Repeat with legacy array responses and confirm no second download.
