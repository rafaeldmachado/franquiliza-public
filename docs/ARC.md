# Arc UI implementation

The frontend uses the public Arc registry source, not lookalike controls. Components live in `frontend/components/arc`; `registry-lock.json` records each registry URL and its downloaded source hash. The foundation stylesheet is imported once in the root layout. Geist and Inter are bundled locally through Fontsource. No Pro source is used or reconstructed.

## Shared compositions

`frontend/components/workspace/ui.tsx` owns PageHeading, Section, LoadState, SaveState, StatusBadge, PersonLabel, DateRange, ProductTile, ExternalAction and NothingHere. Internal catalog and public storefront share ProductTile; dashboard and scheduling share PersonLabel and tables; every module shares loading, error and save treatments. AppShell owns store selection, account menu and navigation. Network reads and mutations share hooks.

Arc components in use: Button, Card, MetricCard, AnimatedCounter, Badge, Avatar, Alert, Skeleton, EmptyState, Input, SearchField, Select, Checkbox, Switch, Textarea, DatePicker/Calendar, DateRangePicker, Tooltip, Breadcrumb, LineChart, Progress, SortableDataTable, Dialog, Drawer and UserMenu.

Page headers and bordered sections are small semantic layout compositions. Arc's free page-header block contains a fixed sample project with no props, so it is intentionally not embedded. The sidebar uses the same Arc buttons and Drawer navigation rather than copying a licensed sidebar block.

## Vendor extensions

- Select supports labeled Radix groups and uses the same inset as MultiSelect.
- MultiSelect reuses the Arc Select trigger, options and themed overlay. Radix Dropdown Menu provides grouped checkbox items, keyboard navigation and focus return. Options below a labeled group use a small logical inset.

- MetricCard accepts optional `prefix`, `decimals`, and `locale`, forwarded directly to the existing Arc AnimatedCounter. This lets every metric use one shared implementation while formatting BRL and decimal values correctly.
- UserMenu sign-out strings and Drawer close label are translated to Portuguese. LineChart accessible summaries/status and SortableDataTable sort/selection labels are Portuguese; table collation uses `pt-BR`.
- MetricCard accepts a nullable `value` and `missingLabel` to display unavailable facts explicitly; numeric formatting is preserved.
- Card accepts `titlePrefix` for metadata directly above the tile heading. Select accepts `contentStyle` to carry store theme tokens into its portaled options. The storefront photo viewer reuses Arc Dialog and Button.
- SortableDataTable accepts `serverSort` for a controlled sort that keeps the order returned by a paginated API. Headers retain the standard sort interaction and accessible state.

Other component sources/styles remain the registry versions except for the additional documented extensions below. Registry hashes describe upstream downloads before these documented extensions. Updates must preserve these extensions or replace them with equivalent upstream APIs.

## Adding UI


Read the component markdown, install from `@uiarc` (configured in `frontend/components.json`), then compose it in the shared UI layer. Follow `frontend/AGENTS.md`. Do not add native button/input/select/table replacements or custom chart SVGs when Arc already covers the behavior. Layout CSS belongs in modules and uses foundation semantic tokens; component internals are not restyled.

## BI revision — 2026-11-18

The free Gauge, Tabs and SegmentedControl components were added from the public registry with source hashes in the lock. Gauge accepts `formatValue(raw)` so a 130% reference scale still reads the actual reference percentage; otherwise the upstream default would show percentage of the gauge maximum. Tabs scroll labels are Portuguese. SegmentedControl supports disabled options and optional deselection for catalog filters. Arrow keys skip disabled options.

MetricCard adds `compact` for short labels, values and optional comparison below the value; the full definition remains on the card's title. This prevents long comparison badges from overflowing narrow cards. SortableDataTable adds `minWidth` through its own CSS variable; desktop keeps readable columns and internal scrolling, while its existing mobile record layout retains width zero minimum. Shared DateRange uses numeric Portuguese dates so the full date fits mobile controls.

Recharts 3.11 is the documented exception for BI plot rendering: the installed Arc LineChart cannot render the required stacked/grouped bars, mixed bar/line histogram with a secondary percentage axis, or independently missing actual/forecast horizons. Charts retain Arc Section/Button controls, foundation colors, bounded data and an accessible value table. Gauges use Arc; no chart/control SVG was hand drawn. The management dashboard is dynamically imported so other application sections do not eagerly load the reporting/chart code.

## Design system 1.0 — 2026-11-18

- TabsList adds a public `variant="cards"` for equal-width KPI tabs, preserving Radix keyboard selection and Arc overflow/focus behavior. Card scroll targets expand to 44 px on mobile/touch; focus reveal measures their actual width. TabsContent adds `animated={false}` for data-heavy panes: KPI tabs keep selection feedback but unmount old filter controls immediately, avoiding two accessible filter forms during an exit transition. Existing defaults remain unchanged.
- MetricCard adds `variant="inline"`: phrasing-only label/value/context for tab labels, using the existing locale-aware AnimatedCounter. Existing card/compact variants remain unchanged.
- Select and SearchField add `labelHidden`, retaining the associated screen-reader label. Select adds `contentClassName` so its portaled menu can receive the scoped `.fq-system` theme. No vendor internals are styled by business CSS.
- SortableDataTable mobile sorting/selection controls have a 44 px minimum on coarse pointers.
- Dialog close and SearchField clear labels are Portuguese. ContextHelp composes the installed Arc Dialog for identical keyboard/touch behavior. The subsequently available public Tooltip registry is now installed, backed by Radix Tooltip; the summary appears on hover/focus without interrupting work.
- MiniTrend uses the already-installed Recharts area plot: Arc LineChart includes axes, legends and interactive behavior inappropriate inside a compact tab. It is static, bounded, noninteractive and hidden from assistive tech. The KPI card labels the series and uses dashes for estimates. Button and TabsTrigger expose an optional `background` slot outside their animated label so the plot can fill the card without targeting vendor internals. Full line charts still use Arc.

The public Arc screen/block previews informed composition only. The scoped token set, Workspace and analytical/operational recipes are Franquiliza code. Registry source hashes remain unchanged and continue identifying upstream downloads, not edited local files.

## Composition revision — 2026-11-19

Public DateRangePicker, Breadcrumb and Tooltip sources are installed with downloaded hashes in the registry lock. DateRangePicker adds `referenceDate` for store/snapshot-relative presets, Portuguese actions/navigation/count labels, and whitespace-normalized date formatting to avoid Node/Chrome Intl hydration differences. The trigger remains disabled until client clock hydration; calendar/preset behavior remains upstream. Breadcrumb collapses ancestors on mobile.

MetricCard inline labels accept an optional `indicator` for accessible status icons/text. The surrounding composition can set `--arc-metric-inline-backdrop` to place a translucent backing behind the label, amount and context. Card Tabs expose a visible connected active outline above semantic tab tints, without negative-z stacking. EmptyState defaults to SearchX rather than a folder; domain-specific missing-data states provide appropriate icons. These are documented vendor extensions, not downstream CSS targeting private internals.

### File-tab refinement

The cards variant animates its own native border/geometry locally, without the shared Motion `layoutId` selection that would cross neighboring KPI cards. Selected tabs rise 8 px and use a modestly larger flex share, with no bottom divider; inactive tabs keep their own outer borders. Scoped `--tabs-card-{neutral,positive,warning,negative}-surface` variables preserve identical colors in selected/unselected tabs. KpiTabs passes its selected tone to the shared frame; the filter bar inherits that exact surface. The pane owns its side/bottom border, avoiding a second rectangular card around the tabs. Standard Tabs styling and keyboard/overflow behavior stay unchanged.

### File-tab motion correction

TabsList supplies a variant context to its triggers. Standard pills retain the existing shared Motion selection; file cards omit it and animate margin/padding/flex share and bottom-border color together using scoped 180 ms ease-out tokens. Opposing margin/padding changes keep numbers and the pane/filter row stationary. The filter background uses the same timing, and reduced-motion disables both transitions. End-state tab shapes, retained semantic colors, keyboard selection and overflow navigation are unchanged. Browser frame sampling confirmed multiple intermediate heights, zero vertical label/filter drift and no traveling outlines; reduced motion produced one immediate geometry state.

### Pointer focus and mobile filter sheets

TabsTrigger tracks pointer selection before Radix's programmatic mouse-down focus. Only that trigger suppresses the outline width; keydown or blur restores normal keyboard focus. Consumer event handlers remain composed, and DOM focus/roving keyboard navigation remain intact. A blanket `outline:none` or click-time blur is not used.

DrawerContent adds a public `bodyClassName` slot so the filter sheet body can fill its bounded height. DateRangePicker scrolls its nearest scrollable ancestors into view and returns to its trigger after closing; the calendar works inside a fixed modal instead of trying to scroll the window behind it. Source hashes continue to identify upstream downloads.
