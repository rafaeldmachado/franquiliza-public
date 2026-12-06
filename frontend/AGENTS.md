# Frontend UI

- Before UI work, read [the design system](../docs/DESIGN.md) and [component contracts/recipes](../docs/design-system/COMPONENTS.md). These persist user-approved decisions across sessions. Reuse `components/system` blocks and scoped `design-system/tokens.css`; add new shared patterns to the local `/design-system` workbench. Do not redesign foundations per screen.
- Preserve the composition hierarchy: gray app frame → breadcrumb page title bar → padded page → KPI tabs attached to their pane. Pane filters never change headline KPIs. Use right-aligned calendar/preset date ranges with dates in the closed trigger, neutral number foregrounds with status icons/tints, hover tooltips plus detailed help modals, and domain-appropriate empty-state icons.
- Mobile Dashboard uses KPI overview → one topic with Back and one compact filter-sheet trigger. Preserve store/topic preferences and overview scroll/focus; do not restore a clipped KPI rail or wrapping dashboard filter row. Pointer clicks have no focus ring; keyboard navigation keeps one.
- Migrate legacy pages deliberately: one compact header, neutral frame, no Gestão sidebar group or explanation bands. Keep real authorization/data/actions intact. Do not apply scoped tokens globally.

- Use the installed Arc UI library for matching UI before creating a new component. Import foundation.css once in the root layout. Registry: https://uiarc.dev/r/{name}.json. Read each component's documented props at https://uiarc.dev/components/{name}/markdown.
- Reuse business compositions from components/workspace/ui.tsx across internal screens and the public storefront. Extend an existing composition instead of copying its markup.
- Use Arc Button, Input, Select, SearchField, Checkbox, Switch, DatePicker, Badge, Alert, Skeleton, EmptyState, Dialog/Drawer, MetricCard, LineChart, Progress, Avatar, Card and SortableDataTable. Do not recreate these with raw controls, custom SVG charts or global CSS.
- Keep page layout in CSS modules, with semantic Arc foundation tokens. Do not style vendor component internals. Preserve legacy readable type/control overrides in app/globals.css; migrated workspaces use the scoped design-system tokens instead of new global overrides.
- Use plain Portuguese labels. No promotional slogans, eyebrow labels, decorative cards, fake metric trends, or icons in colored tiles.
- New metrics use the shared, locale-aware Arc MetricCard extension. Record any necessary vendor changes in docs/ARC.md; preserve registry provenance in components/arc/registry-lock.json.
- Verify build/types and desktop/mobile browser interactions when UI changes.

<!-- BEGIN:nextjs-agent-rules -->

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->
