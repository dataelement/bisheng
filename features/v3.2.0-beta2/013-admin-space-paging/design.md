# Admin space paging: design

GET /knowledge/space/admin/list accepts optional space_kind (department or normal) and order_by (update_time, create_time or name). Apply tenant-matched binding existence before counting and paging. Omission preserves the mixed list. Deploy backend first. Scope the query by group, sorting and filters. Observe each expanded group end inside the navigation viewport with 200px prefetch.
