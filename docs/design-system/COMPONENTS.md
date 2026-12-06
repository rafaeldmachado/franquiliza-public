# Building with the Franquiliza system

Read [DESIGN.md](../DESIGN.md) first. Source: `frontend/components/system`. Local reference: `npm run design:dev` → `/design-system`. Tokens: `frontend/design-system/tokens.css`. Existing screens are not automatically migrated by importing tokens.

## Component contracts

| Block | Inputs | Use / avoid |
| --- | --- | --- |
| `Workspace` | title, optional breadcrumbs, context, navigation, active, account, actions, children; optional onNavigate | Gray application frame, white page window, breadcrumb title bar and padded page content. Pass authorized navigation. Product destinations use `href`; onNavigate serves workbench/local views. The desktop rail and mobile Drawer keep the context picker accessible when the current store has no destinations. Includes a skip link and collapsible desktop rail. Do not nest a second topbar/PageHeading. |
| `KpiTabs` | typed items, selected value, onValueChange, optional filters/mobileFilterLabel, children | Controlled Radix/Arc tabs with KPI labels and optional full-card trend backgrounds. The selected outer tab is slightly taller/wider, retains its semantic surface and connects without a bottom border to the identically tinted filter bar. Use a 180 ms local rise/settle and matching filter-color transition, with fixed number/filter-row positions. File tabs have no traveling shared highlight; standard pill tabs keep Arc's gliding selection. Reduced motion switches instantly. On mobile, authorized cards are navigation buttons; charts mount only after selection, with Back and a filter sheet. Back restores card focus/scroll. Product links control the mobile detail state so a directly linked topic opens immediately. Filter authorized topics before rendering. Desktop Arrow/Home/End navigation works; pointer clicks suppress only their focus ring. No buttons inside a desktop tab. |
| `KpiTab` | id, label, nullable value, context, optional prefix/suffix/decimals/tone/signal/trend | Context states period/comparator. `tone` is a defined business conclusion, never inferred from slope. `signal` pairs the subtle tab tint with a labeled icon; numeric foreground stays neutral. Each trend has a label, values and an optional estimate flag. Estimated trends are dashed. Null means unavailable, zero means observed zero. |
| `FilterBar` | children, optional trailing and accessible label | The one filter/search row for that context. Controls align to the right. Do not add a duplicate date label; the range trigger already shows the interval. Optional result/reset actions belong to that context. On mobile, place secondary controls in a sheet and retain only primary search in operational toolbars. Dashboard passes its filters through KpiTabs instead of leaving a wrapping row above charts. |
| `FilterSelect` | Arc Select props | Hides the visible field label while retaining the associated accessible label. Portal receives the same scoped theme. Selected text must identify its purpose. |
| `DataPanel` | title, optional metric/detail/help/action, span, children | A titled task/analysis block with optional local readout. Spans: third, half, twoThirds, full. Essential period/unit is visible; definition in help. No nested cards by default. |
| `AnalysisGrid` | children, optional inset | Six-column shared grid, collapsing to one column on mobile. Use `inset={false}` inside an already padded pane. Put the selected KPI's exact measure first. |
| `Breakdown` | rows: label/value/formatted, optional colored segments; optional valueLabel | Ranked magnitudes with quiet bars and readable numbers. Set the value to the total when rendering segments and include their counts in the formatted label. Use a chart for signed values that need a zero baseline. |
| `ContextHelp` | label, optional summary, children | Small info action with an Arc Tooltip on hover/focus and an Arc Dialog on click; works on touch and keyboard. Keep definitions near their measure. Do not put this interactive control inside a KPI tab. |
| `StatusValue` | tone, children | Neutral amount foreground with a semantic status icon. Include sign or text so color is redundant. |
| `MiniTrend` | optional labeled trend, nullable points | Full-card Recharts area layer behind the text. Fades from the line toward the bottom. A series needs two adjacent observations. Unknown points leave gaps and unknown series keep the shared background wash. The card’s visible caption identifies its series. |
| `useSavedPreference` | stable scope, fallback, stable allowed-values list | Versioned, validated, failure-tolerant localStorage preference. Product scope: user/tenant/store/topic. Fixed dates/complex filters need their own validated schema. |

`IntegrationGroup` labels a responsive grid of provider cards. Use `IntegrationLogo` in the Arc Card `titlePrefix` slot, with the provider name as the heading. The workbench shows this composition in Sistema visual.

`DateRangeFilter` takes `{value:{start,end,preset?}, onChange, clock, minDate?, futureDays?}`. Use `useSavedDateRange(scope, clock, defaultPreset)` for validated, storage-failure-tolerant v2 preferences. Scope includes authenticated user, tenant, store and topic. A custom range is preserved; relative presets advance with the clock. v1 preset preferences are replaced by v2 defaults.

`TitleBarActions` portals actions/help into the frame header. `PageHeading` uses this slot inside the frame, removing repeated h1/subtitle bands; public pages retain their standalone heading. Dashboard filters stay inside the selected KPI pane. Headline KPIs use a scoped, unfiltered current/MTD/next-seven-day report. Signed-in `Section` renders the shared panel and moves definitions into contextual help.

For chart/table/form/detail behavior use the actual Arc primitives. Extend an existing domain block in `components/workspace/ui.tsx` before creating another PersonLabel/ProductTile/etc. Import `Workspace` directly from its module for non-analytical pages; keep chart dependencies out of unrelated product bundles.

## Recipes

### Analysis

```tsx
import { Workspace } from "@/components/system/workspace";
import { AnalysisGrid, DataPanel, FilterBar, FilterSelect } from "@/components/system/blocks";
import { KpiTabs } from "@/components/system/kpi-tabs";
import { DateRangeFilter, dateRangeSummary } from "@/components/system/date-range-filter";

<Workspace {...authorizedWorkspaceProps} title="Dashboard">
  <KpiTabs items={authorizedKpis} value={topic} onValueChange={setTopic}
    mobileFilterLabel={dateRangeSummary(range, storeDate)}
    filters={<FilterBar><DateRangeFilter value={range} onChange={setRange} clock={storeDate}/></FilterBar>}>
    <AnalysisGrid>
      <DataPanel title="Vendas acumuladas no dia" metric={formattedToday}>
        {/* Arc LineChart using scoped, bounded BFF data */}
      </DataPanel>
    </AnalysisGrid>
  </KpiTabs>
</Workspace>
```

The BFF authorizes before returning metrics. Never fetch a financial payload then hide it using a tab. Preserve the date/role/store semantics in [DESIGN.md](../DESIGN.md).

### Operational list

`Workspace → FilterBar(SearchField + relevant filters) → AnalysisGrid → full-width DataPanel(SortableDataTable) → contextual Drawer`.

Reuse selection, sort, row identity, person/product labels and pending states. Search state belongs to the list; changes should not reset store selection. Details/actions remain near the selected record. The workbench Clientes screen shows the list; Lista da Vez demonstrates truthful missing operational data. The shared store-floor route uses `Workspace` with empty navigation for a compact breadcrumb frame and keeps the turn outcome controls next to the selected seller.

### Configuration

`Workspace → task sections → Arc fields → local save/cancel + SaveState`.

A small form does not need KPI cards, a filter bar or decorative grid tiles. Use Dialog/Drawer for focused work; preserve validation/dirty state on failure. Use existing SaveState/ConfirmDialog/audit behavior. Reference actions and recovery states are in Sistema visual.

## Visual verification and adoption

Run `npm run test:design`, `npm run typecheck`, `npm test`, `npm run build`. Browser tests start an isolated development workspace, use installed Chrome by default and never authenticate to production. Screenshots are test artifacts; approve desktop and mobile composition before migrating a product screen. The release must still return 404 for `/design-system`.

Migrate by task: apply Workspace, remove the old stacked heading, reuse filter/panel blocks, preserve actual authorization/data/actions, add a reference state, verify keyboard/mobile. Do not apply the scoped tokens globally to make every legacy page look changed. Update [HANDOFF.md](../HANDOFF.md) with the exact adoption boundary.

## Visual references

Captured from the executable workbench at 1440 × 960 / 390 × 844, using the real masked aggregate fixture. These record composition; the interactive workbench remains the living reference.

- [Dashboard desktop](references/dashboard-desktop.png), [mobile KPI overview](references/dashboard-mobile.png), [owner overview](references/dashboard-mobile-owner.png), [mobile detail](references/dashboard-mobile-detail.png), [mobile filters](references/dashboard-mobile-filters.png) and [selected file tab](references/kpi-tabs-desktop.png).
- [Financeiro](references/finance-desktop.png), [estoques](references/inventory-desktop.png) and [date interval picker](references/date-range-desktop.png): real masked bank/stock evidence, status tabs and calendar/presets.
- [Clientes](references/customers-desktop.png): the same shell/filter/panel system in an operational list.
- [System library](references/system-desktop.png): foundations, status, recovery and form behavior.
