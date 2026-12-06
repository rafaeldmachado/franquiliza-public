# Franquiliza design system · 1.1

**Calm frame, expressive data, immediate action.** The system is implemented as scoped tokens and reusable React blocks, with a local workbench demonstrating their reuse. This is the source of truth across coding sessions. The signed-in application shares this frame and its section panels. The product Dashboard uses the five-KPI composition with authorized detail views and the existing analytical charts. The workbench demonstrates the same interactions.

Start the reference workspace with `cd frontend && npm run design:dev`, then open `http://127.0.0.1:3004/design-system`. It is enabled only in development with `FQ_DESIGN_SYSTEM=true`; production returns 404. [Component contracts and recipes](design-system/COMPONENTS.md) explain how to build with it. [BI-DESIGN.md](BI-DESIGN.md) preserves the preceding implementation/data evidence.

## Identity and principles

| Principle | Concrete rule | Tradeoff |
| --- | --- | --- |
| Content earns the space | One 52 px header; no subtitle/help/search bands stacked above content. A padded page area begins immediately below the breadcrumb title bar. | Definitions move to contextual help. Labels, units and periods must stand alone. |
| One working environment | Gray navigation/frame around one inset white workspace. Dashboard is a peer of Lista da Vez, Vitrine and other tasks. No Gestão section or sidebar item for each dashboard topic. | Navigation is organized around work, not internal architecture. |
| Dense, never cramped | Shared surfaces, aligned numerals, short labels, 12–20 px gaps; readable 14 px content/13 px metadata. | Fewer decorative wrappers, not smaller type everywhere. Touch controls expand to 44 px. |
| Data has the expression | Blue, teal and purple categorical charts; red/orange/green express explicitly defined business outcomes. Neutral navigation and primary actions. | Rising revenue is not automatically green; rising expenses are not automatically red. |
| Interaction creates engagement | Select a KPI to focus; scrub a chart; sort a list; keep filters and store context; reveal details where the decision happens. | No ornamental animation, invented trends, confetti, rotating cards or distracting live flashes. |
| Honesty is visual | Distinguish zero, empty, loading, stale, error and unavailable. Projection is labelled and dashed. | A missing fact can leave a block unavailable; never manufacture a complete-looking dashboard. |

The signature is the relationship between the gray frame, crisp white work surface, compact, subtly tinted KPI tabs, carefully aligned data and restrained analytical color. Do not introduce a new aesthetic for each module.

## Foundations

The executable source is [tokens.css](../frontend/design-system/tokens.css), scoped by `[data-fq-system]` or `.fq-system` for portals. Import once through the root layout. Scope each migrated workspace; never copy token values into page CSS. The current release is **light theme only**.

| Foundation | Contract |
| --- | --- |
| Surfaces | `--fq-frame` #f1f2f3 → `--surface` white → `--surface-muted` #f7f8f9. Gray frame surrounds the white page window. KPI tabs form the top edge of their pane. The selected file-shaped tab rises 8 px and grows slightly wider, with its own outer border and no bottom divider. Its semantic tint continues into the filter bar; no inset tab outline or surrounding rectangular card. Status icons remain visible. |
| Text | Geist display/numbers, Inter body/controls; bundled locally. Body 14, metadata 13, annotations 12, headings 14–18, headline values 26–32 px. Use `pt-BR`, BRL and tabular numbers. |
| Geometry | Sidebar 224 px, collapsed 64; workspace inset 8; header 52 minimum; controls 32/36/40, 44+ on touch. Radii 7 controls, 10 panels, 12 workspace. |
| Layout | Four-pixel rhythm, 16 px grid gap, 20 px page padding (12 on mobile), 20 px panel padding; six-column analysis grid with 2/3/4/6-column spans. Values and plot baselines align across sibling panels. |
| Responsive | Sidebar becomes an Arc Drawer below 900 px. At 640 px and below, Dashboard starts with all authorized KPI cards only. Tapping one opens its topic with Back and one compact date/filter-sheet trigger on the same row; no clipped KPI rail or wrapping filter toolbar. Back restores the overview position; per-topic filters persist. Analysis becomes one column; tables use Arc's mobile record layout. |
| Charts | `--fq-chart-primary`, secondary, tertiary, comparison, projection. Time on x; labelled unit; honest baseline/domain; bounded points; legends only when needed. Do not encode meaning only in color. |
| Business status | `--success` #187347, `--warning` #a44b08, `--danger` #be303a. Always pair with sign, label, icon or comparator. Missing evidence stays neutral. |
| Motion | File tabs rise/settle locally in 180 ms with the filter tint on the same ease-out timing; labels and pane geometry stay fixed. Do not slide an outline across neighboring KPI cards. Standard pill tabs retain Arc's gliding highlight. No decorative entrance cascades. Headline trends are static; active selection and value changes provide continuity. Respect reduced motion; no layout shifts from loading. |
| Elevation | No panel drop shadows. Overlays may use Arc elevation; borders and surfaces do ordinary grouping. |

Use semantic Arc aliases for standard controls and `--fq-*` for Franquiliza geometry/chart roles. Raw colors belong only in the token file. Essential text remains readable; do not lighten it to create hierarchy. Use spacing and weight instead.

## Reusable layers

1. **Tokens:** surfaces, typography, geometry, status, analytical palette.
2. **Arc primitives:** Button, Input, Select, SearchField, DatePicker/DateRangePicker, Tooltip, Breadcrumb, Dialog/Drawer, MetricCard, LineChart, SortableDataTable, Skeleton, EmptyState, etc. Use actual installed components.
3. **Franquiliza blocks:** Workspace, KpiTabs, FilterBar/FilterSelect, DataPanel, AnalysisGrid, Breakdown, ContextHelp, StatusValue and MiniTrend, in `frontend/components/system`.
4. **Screen recipes:** analysis, operational list, configuration. Dashboard, Clientes, Lista da Vez and the component/state library demonstrate the same system in the workbench.

Use existing domain compositions from `components/workspace/ui.tsx` where they already fit. During migration, replace their outdated page framing with the system; do not retain two competing page-header styles on the same screen. The public storefront can reuse tokens/domain controls but does not acquire the internal sidebar.

## Dashboard contract

Compact KPI cards double as accessible tabs. First chart row repeats the exact card measure in one or two plots; subsequent blocks explain drivers. There is one right-aligned contextual filter row inside the selected pane above the grid. KPI values, periods and trends remain independent of pane filters. The trend layer fills each card behind its label, amount and context. A soft gradient sits under the curve. The KPI text uses a light translucent backdrop with softened edges, and status badges use a translucent status tint. A brief caption identifies the series, estimates are dashed, and missing days leave gaps. Cards without a reliable series retain the same washed background. Amount foregrounds stay neutral and status uses a labeled icon with a subtle surface tint. Search appears only for searchable content.

| KPI | Headline and supporting interpretation | Access/default |
| --- | --- | --- |
| Financeiro | **Lowest cash balance over the next seven days**, without new sales and with projected sales. Red negative; green positive. Use a dated confirmed balance or explicitly declared full-history reconstruction, settlement dates and net fees; never count existing AR twice. | Owner desktop default; mobile starts at KPI overview. Finance-authorized roles only. |
| Vendas | Live cumulative intraday and month-to-date sales. The card trend plots daily revenue in the month. Orange below paced monthly target, red below same month last year, green above target. No target evidence → neutral. | Manager desktop default; mobile starts at KPI overview. Seller scope remains their own results. |
| Estoques | Healthy inventory **weighted by inventory value**; supporting availability, coverage, age and selling velocity. Rules configurable by category/business; never apparel-specific or an opaque score. | Owner/manager as authorized. |
| Capital de giro | **Cash + AR − AP**. Red negative; green positive. Stock valuation is separate from this user-defined measure. | Hidden from managers; financial permission required. |
| Relacionamento | New customers and **retention of the known-customer cohort**. Proposed precise rule: freeze identified customers with a valid purchase before the period starts; count those who return during it. New customers are separate. | Scoped customer access; owner/manager. |

UI visibility does not authorize data: the BFF must enforce tenant, store, role and seller scope. The workbench profile selector is a local visual example, not an auth mechanism.

Filters persist per user/tenant/store/topic in validated v2 localStorage. Save relative presets as presets and custom intervals as ISO dates; resolve presets against the store/snapshot clock. Never persist tokens or business/customer records. Presets: this/last week, this/last month, this year, last three months, custom. Cash is forward-looking; positions have an as-of date; retention has an observation window. Never force incompatible time meanings into one date filter. Use the installed Arc DateRangePicker with calendar interval selection and presets. The closed trigger displays the selected interval itself. Do not duplicate it in a separate label. Both product dashboard and workbench use this shared filter. An explicit date interval in a product URL takes precedence over the saved preference. On a product deep link, mobile opens the linked topic directly.

## States and content

- **Loading:** retain block geometry and filters, use Arc Skeleton with an accessible status; when refreshing, keep previous data and its timestamp.
- **Zero:** render `R$ 0,00`/`0` when observed. **Empty:** no matching records, with an adjustment action when useful.
- **Unavailable:** short missing-evidence label and optional info control. Do not draw a zero line or invent a baseline.
- **Error:** local retry, preserve filters, no raw backend exception. **Stale:** keep the value visible with its observation time and refresh action.
- **Focus:** pointer selection retains DOM focus without drawing a focus ring; keyboard navigation keeps a visible indicator. Do not blur clicked tabs or globally remove keyboard outlines.
- **Actions:** one primary per task, local secondary/cancel actions; pending/success feedback is adjacent. Destructive actions follow existing confirmation/audit rules.
- **Help:** a nearby info icon shows a short tooltip on hover/focus and opens an accessible detailed modal on click/touch. No permanent implementation notes or explanatory paragraphs on recurring working screens.
- **Names:** Portuguese task language; no promotional slogans, uppercase eyebrow text, decorative icon tiles or mixed English finance labels.

## Evidence and open domain choices

The workbench uses deterministic aggregates from the real masked Grafana fixture, including the known-customer denominator from historical orders. Rebuild with `npm run design:fixture`; the artifact records its source hash. Revenue is `valorLiquido − valorAdiantamento`, excluding canceled orders. The detail window reconciles to **777 sales / R$ 305.616,96**. Historical context supports first purchase; it is not a lifetime guarantee. The supplemental pi-server fixture contains 5,143 actual bank transactions from 27 November 2024 through 18 November 2026, including 466 in the test window. The owner declares the whole history: a zero-before-first-entry assumption reconstructs booked cash of R$30,982.07, not bank-reported available cash. Stock has 15,530 real SKU positions observed on 19 November; 9,771 earlier grouped observations are daily positive maxima, not SKU closes. Stock health is 33.23% by positive reference-cost value under explicit age/coverage rules. Unreported reservations/availability, sales targets and residual debt balances remain unknown. Cash + AR − AP stays partial when residual balances are absent; the contractual trajectory is a separately labeled estimate. See fixture provenance (private fixtures, omitted from this snapshot).

Metric choices still needing confirmation: target pacing and precedence when target/year signals disagree; overlaid versus synchronized cash scenarios; category-specific inventory threshold overrides (current default: old after 180 days, excess above 180 coverage days, new-item grace 30 days; current reference cost is an estimate). These choices belong in domain specifications, not in generic component APIs. Do not block reuse or silently invent answers.

## References and change rules

Public [Arc Metrics dashboard](https://uiarc.dev/components/screens/metrics-dashboard), [Sidebar](https://uiarc.dev/components/blocks/sidebar), [Market terminal](https://uiarc.dev/components/screens/market-terminal) and [KPI drilldown](https://uiarc.dev/components/blocks/kpi-drilldown) informed density, focus and shared-surface composition. We use public references and free primitives; no Pro source is copied or reconstructed. Registry provenance/extensions are in [ARC.md](ARC.md).

Before each UI task, read this document and the component contracts. Reuse first; extend a public API when a new case repeats. Add a workbench example before claiming a new shared pattern. Update tokens, component contracts and references in the same change. User decisions override older screenshots/specs. Do not reset the visual direction during a new session.

Acceptance: useful KPI values before 120 desktop pixels; sales plots start before 440; no explanatory preamble; no horizontal page overflow at 390 px; keyboard tabs/menu/help/retry work; 44 px touch targets; no color-only status; production workbench route 404; build/types and relevant interaction tests pass. These are verified composition budgets, not permission to shrink typography to force a fit.
