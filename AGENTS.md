# Working on Franquiliza

This public snapshot omits production host runbooks and private fixtures.

- Keep responses and progress updates short. Complete the work; report the result and relevant verification.
- Treat franchise identity, ERP taxonomy, customer preference retention and store workflow defaults as configuration. Set shared rules at the brand and allow store overrides where operations differ. Use catalog field identifiers in reusable code. Verify at least two distinct industries when changing a policy that previously assumed one.
- Challenge requests that add avoidable complexity or conflict with the goal; explain the tradeoff and recommend a simpler approach before implementing.
- Start with [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md). Production host operations live in the private repository.
- Keep credentials, tokens, dumps, database contents and private keys out of Git, logs and replies. Inspect configuration keys or file metadata rather than printing secret files.
- Backend integration tests drop/recreate tables and must use an isolated database ending in `_test`. Never point tests or demo seeds at production. Schema changes need versioned migrations and rollback/backup planning; Alembic now adopts the original schema and tracks ordered revisions.
- Preserve the composition hierarchy: gray app frame → breadcrumb page title bar → padded page → KPI tabs attached to their pane. Pane filters never change headline KPIs. Use right-aligned calendar/preset date ranges with dates in the closed trigger, neutral number foregrounds with status icons/tints, hover tooltips plus detailed help modals, and domain-appropriate empty-state icons.
- Every UI task starts with [docs/DESIGN.md](docs/DESIGN.md) and [component contracts](docs/design-system/COMPONENTS.md). Preserve the agreed visual direction across sessions; use the executable workbench, not a fresh aesthetic.
- Frontend changes must follow [frontend/AGENTS.md](frontend/AGENTS.md): use installed Arc UI components and shared compositions, readable sizing, semantic tokens and Portuguese labels. Preserve tenant/store authorization, module entitlements, idempotency, audit events and append-only attendance behavior.
- Frequent queries over growing collections require validated, bounded server pagination before row hydration and stable ordering. Run efficient, separately scoped aggregates over the full filtered set and avoid recomputing them on page navigation.
- Keep administrator, environment and deployment instructions out of user-facing frontend copy and API errors.
