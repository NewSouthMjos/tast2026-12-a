## Merge departments
HR admins need to fold a duplicate department into the canonical one.

Implement `POST /departments/merge`: reassign every `Employee` and `Asset` linked to `source_id` so it points at `target_id`, delete the source department, and notify the external search-index webhook so the directory stays in sync.

The product is multi-tenant. Callers pass the active tenant in the `X-Project-Id` header, and reads go through `GET /departments/{department_id}` (department details plus counts of linked employees and assets).

HR managers complain the UI feels frozen when merging large departments — users should see that the merge is progressing.
