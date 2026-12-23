# Admin space paging: test-cases

1. Use 201 spaces per group. Verify department page 2 precedes personal page 1. At exactly 200 there is no next page.
2. Collapse departments before page 2. Verify personal opens immediately. Close both, then reopen; no duplicate first page.
3. Fail personal page 2. Keep page 1, then retry only page 2.
4. Search, sort and filter abnormal spaces. Switch tenant and verify rows from the previous tenant disappear.
