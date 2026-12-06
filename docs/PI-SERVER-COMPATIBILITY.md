# Canonical model and pi-server compatibility

Source review: pi-server `origin/main` at **f79d980a0b707644a387e2a4213e7e1918573d9f**, dated 2026-11-17. The checked-out pi-server worktree was on an older October branch, so the review used the local Git object's current main snapshot. No production database, credentials, customer exports or product-photo binaries were copied. `fastapp` is interpreted as pi-server's `fastapi` service. The source field/panel inventory is recorded in `backend/tests/fixtures/pi_server_compatibility.json`.

## Model

The [complete UML reference](DATA-MODEL.md) includes all persisted entities, JSON value objects and reporting-view fields.

The model separates commercial intent, physical movement, financial obligations and fiscal evidence. Their IDs and totals cannot be added together as if they were separate sales.

```mermaid
erDiagram
    CONNECTION ||--o{ SOURCE_RECORD : observes
    SOURCE_RECORD ||--o{ SOURCE_REVISION : retains
    SOURCE_RECORD ||--o| PRODUCT : normalizes
    SOURCE_RECORD ||--o| PARTY : normalizes
    SOURCE_RECORD ||--o| DOCUMENT : normalizes
    DOCUMENT ||--o{ DOCUMENT_LINE : contains
    PRODUCT ||--o{ INVENTORY_BALANCE : references
    PRODUCT ||--o{ RESERVATION : references
    PRICE_LIST ||--o{ PRICE : qualifies
    SOURCE_RECORD ||--o| OBLIGATION : normalizes
    OBLIGATION ||--o{ PAYMENT_COMPONENT : reports
    OBLIGATION ||--o{ SETTLEMENT : settles
    PAYMENT ||--o{ SETTLEMENT : allocates
    CONNECTION ||--o{ WEBHOOK_SUBSCRIPTION : subscribes
    WEBHOOK_SUBSCRIPTION ||--o{ WEBHOOK_INBOX : queues
```

Product/party/price references are connection-qualified external references, rather than mandatory foreign keys: an ERP account may not expose the target or it may arrive later. Scope/source foreign keys enforce tenant/store/connection consistency for stored observations.

| Layer | Queryable facts and extension points |
| --- | --- |
| Offerings, parties, locations | Optional SKU/barcode/unit, parent/reference, open offering/tracking types, generic variant attributes and classification schemes, creation time and saleability. Goods and non-stock services share the offering model. Parties carry customer/supplier/seller roles. Versioned namespaced extensions retain industry details; attributes preserve suppliers, components, units, lot/serial metadata, dimensions, consent and segmentation. |
| Documents and lines | Orders, purchases, quotes, movements, returns, stock counts, cash reconciliations and fiscal documents remain separate kinds. Original business date and full local sale time are normalized. Lines preserve quantities, cost, allocated/item discounts, taxes, freight, operations and stock buckets. |
| Inventory | Current on-hand/reserved/available/transit are distinct from physical history and individual reservations. Negative stock survives. Historical balances and dated receipts support stock aging and replenishment calculations. |
| Price lists, prices, rules | Eligibility, branch/customer restrictions, priority, validity, promotion/reference-table metadata and price history. Conditional/calculated rules are retained explicitly and never guessed into public unit prices. |
| Finance | Obligation principal/due date/status, reported settlement aggregates, tender components and expected card receipts with gross/net/fees/dates. Outstanding debt and renegotiation IDs are never counted as payments. Actual money movements have their own payment model. Local manual payables/bank imports can use FinanceEntry without a fabricated ERP source. |
| Local business policy | Existing Record/Event storage carries typed daily targets, ERP-to-member links, approved media provenance, expiring parent discounts, ranking profiles and immutable scheduled configurations. Store preferences remain in Store.settings; ERP refreshes cannot overwrite local policy. |
| Provenance | Complete returned JSON and distinct revisions, exact decimal numbers, source and observation timestamps, mapping version/errors, durable webhook generations and progress. Rebuild projections from retained sources after mapping changes. |

Generic media policies use a family reference and an arbitrary variant `selector` (for example `{"COR":"Azul"}`, `{"VOLTAGE":"220V"}` or an empty family-wide selector). Their key is produced by `catalog.media_key(reference, selector)`; the most specific matching approved policy wins. Generic storefront greetings and context replace mandatory apparel terminology/seasons. Existing pi-server policies need this small shape translation. Brand policies reuse this shape and support MP4 and WebM videos. The Milon import preserves verified model/color and EAN matches and stores downloaded copies from the Milon VTEX and Sults URLs. Configure additional approved HTTPS hosts with `ERP_MEDIA_ALLOWED_HOSTS`. [Brand media and the PiServer transfer](STOREFRONT.md#biblioteca-de-mídia-da-marca).

See [the industry-neutral contract and examples](ERP.md#industry-neutral-extensions) for food, service and equipment extensions. This change represents those details without claiming their scheduling, rental or stock-rotation workflows are implemented.

Amounts/quantities use `NUMERIC(28,8)` and `Decimal`; currencies remain explicit. API money is serialized as decimal strings. JSONB attributes allow additive provider/tax/policy fields without another column migration. A new business invariant can still warrant a migration.

## Consumer audit

| Existing use case | Canonical support | Port boundary |
| --- | --- | --- |
| fastapi `/pedidos`, `/vendas`, rolling/daily/weekly/monthly summaries and sales CSV | `erp_reporting_sales`: commercial and legacy net, discounts, CPV, freight, exchanges, card fees, date/time, customer and seller. Relations aggregate independently, avoiding the old installment join fan-out. | Repoint queries/exports to canonical facts and select a revenue basis explicitly. |
| fastapi cash-reconciliation CSV | `cash_reconciliations` imports operation time, terminal, cash/check amounts, reason, notes and closing totals as a distinct document. | Export formatting is a consumer concern. |
| Manual payables, bank transactions, daily targets | Local finance entry schema; typed `daily_target` records retain `daily_value` and `valid_until`, alongside the existing monthly targets. | Bank connectivity and existing CRUD/SSE client routes are not copied. The old forecast function is a stub; no claim of existing forecast parity is made. |
| Lista da vez, reasons, overrides, event corrections and seller administration | Local append-only Event data and Record settings remain separate from ERP; `erp_identity_link` binds a scoped seller to an existing member. | Canonical ERP data supports these operations; detailed queue behavior/UI parity remains the separate operations work already listed in IMPLEMENTATION.md. |
| varejonline-bi identities and multi-store observations | Tenant/store/connection scope replaces the old source user's implicit data boundary; company binding prevents reconnecting an existing source to another ERP company. Seller/customer labels and references remain queryable. | Old raw numeric IDs are not global primary keys. |
| Settlement/receivable timing, MDR, CPV and discount analysis | PaymentComponent holds expected card installments and reported tenders; Source/Obligation preserve provision links; line totals stay separate from receipt totals. | Expected receipts are not claimed as settled cash. Reversals replace components atomically, with raw history retained. |
| Customer RFM/cohorts | Canonical customer identity, consent, purchase dates/times and explicit legacy net; queries group by connection plus customer ID. | Old hard-coded customer names/exclusion IDs are not transplanted. Tenant-specific exclusions require an explicit local policy. |
| Storefront variants, filters, galleries, cart consultation | Product reference and creation time accompany generic variants and classifications. The opt-in `pi-apparel` catalog profile reconstructs the old color/size/category/collection/gender fields; they are not core columns. ERP photo URLs and approved local media/provenance remain separate. The generic catalog retains positive liquid balances, including fractions, and the canonical API retains untracked services. The Milon storefront uses whole pieces and automatically lists active saleable Milon variants from the store's completed ERP stock sync. | The existing pi-server cart/gallery frontend is not deployed or replaced; exact API-money/quantity strings and profile selection require client adaptation. |
| Public ERP prices and parent discounts | Price-list eligibility excludes customer-restricted/purchase-only tables; explicit configured table, priority, expiry, reference prices and expiring parent discounts are supported. Conflicts/unresolved calculated rules return price-under-consultation. Stale stock fails closed. | Complex promotion engines are preserved as rules, not silently approximated. Media from additional hosts must be explicitly allowed. |
| Merchandising profiles, schedules, seasons and ranking | The public catalog ports the pi-server score and diversity formula. It combines canonical sales, receipts, net demand, product age, coverage, effective pricing and collection season. Scheduled campaigns snapshot the profile. | Franquiliza uses its own ERP stock and price eligibility and a deterministic seed per store and local day. Exact live parity remains unverified. |

## Grafana: original 23-panel export

The original repository export contains 23 panels, including repeated panels and panels reusing results. The canonical query families below cover their required data; runnable SQL lives in `backend/app/integrations/grafana.py` and is tested against PostgreSQL.

| Original panel(s) | Canonical source/query family |
| --- | --- |
| Inside day cumulative sales | `intraday`: complete sale timestamps and padded hourly cumulative values |
| Sales vs. best past day @ same weekday | `pacing`: same-hour history and weekday comparison |
| Month to date cumulative sales | `monthly` |
| Monthly sales vs. last month | `monthly` with month/day dimensions |
| Vendas do dia (both occurrences) | `sales` facts; `overview` for totals |
| Resultados por vendedor no mês | `sellers`, `overview` |
| Gross sales (both occurrences) | `sales`: legacy gross, item/header/allocated discounts, exchange and advance tenders |
| Gross sales until the same day in month | `same_day_month` plus sales amount dimensions |
| Net sales in the last 90 days | `daily` |
| Net sales table | `sales` |
| Recebíveis por prazo | `receipts` facts: provision, due date, gross/net, installment count; join to uniquely linked sale/provision for origin-day buckets |
| Vendas por vendedora (both occurrences) | `sellers`, `seller_daily` |
| Clientes | `customers`: recency/frequency/spend, ticket, purchase intervals and percentiles |
| Cohort analysis | `cohorts`: first known purchase across history, connection-qualified customer keys |
| Preço médio, Ticket médio, PA, Taxa de cadastros | `overview` |
| Time window; Entire period | `sales`: timestamps, costs, discounts, fees and provision-linked receipts |

Operator clarification: in this franchise's **troca externa** flow, the exchanged product originally bought at another store is received as a purchase, and the resulting customer advance is applied to a normal new sale. `valorAdiantamento` is that applied external-exchange credit; `legacy_bi_net` is the requested revenue measure excluding these exchanges. Preserve the inbound purchase and full new sale separately. The formula is implemented here, while the old compatibility endpoint retains its commercial-order projection. The new management UI uses this explicit policy; see [retail BI](RETAIL-BI.md). The credit issuance/application lifecycle and original-store linkage are retained as source evidence rather than typed canonical entities. See [operational flows and current gaps](ERP.md#operational-flows-and-current-gaps).

There are two explicit sales bases: `commercial_net` is the order's discounted `valorTotal`; `legacy_bi_net` reproduces the dashboard's `valorLiquido - valorAdiantamento`. Neither is silently relabeled as a fiscal revenue ledger. Returns are stored independently; fiscal-period return valuation remains a separate accounting decision. Canceled orders are excluded from aggregate queries. Unknown costs/amounts remain observable rather than fabricated. These report families preserve the pi-server KPI contract; quantity totals/PA require a common unit or an explicit conversion policy when a business mixes kilograms, hours and pieces. The core retains each line unit and exact fractional quantities.

API access:

- `GET /api/v1/stores/{store}/erp/reports/sales?since=...&until=...`
- `GET /api/v1/stores/{store}/erp/reports/receipts?since=...&until=...`
- `GET /api/v1/stores/{store}/erp/reports/metrics/{family}?since=...&until=...`
- `GET /api/v1/public/stores/{slug}/catalog`
- `GET/PUT /api/v1/stores/{store}/policies/{kind}[/{key}]`

Fact reads have bounded pages; metric queries have bounded result pages and a statement timeout. PostgreSQL views use security-invoker semantics, and API reads always constrain tenant and store. Direct Grafana database access still needs a dedicated store/tenant-restricted reader, not shared owner or application credentials. A Grafana dashboard/provisioning change was not made on pi-server. Existing dashboard SQL must be translated to these facts or consume the scoped API; no unsafe shared `pedido` compatibility table is exposed.

## Verification boundary

Regression fixtures test local sale time, money formulas, two-installment joins without duplicated revenue, card fees, taxonomy/variants, price eligibility, expiring discounts, stale stock, local policy isolation, schedule overlap and every Grafana query family. Webhook tests cover acknowledgment durability, repeated identical notifications, events during processing, origin/path/contract/capability checks, leases, pause/resume, remote registration/deletion and failure recovery.

This is source- and fixture-verified compatibility of the data layer. Live ERP responses, storefront rendering, exact dashboard output against real records, and pi-server production behavior have not been reverified or changed.

The subsequent authenticated audit covers six current Grafana dashboards and 72 panels, with topic screens, role-scoped BFF, consolidation and forecasting implemented in [retail BI](RETAIL-BI.md). Original database SQL is not exposed to dashboard users. Production numeric parity remains pending ERP authorization.

## Supplemental read-only evidence · 2026-11-19

The bank/stock fixture (private fixtures, omitted from this snapshot) reads the Fastapi Banco Inter ledger and varejonline-bi inventory tables without changing either application. Typed banking facts and grain-aware inventory observations now feed store-isolated DuckDB generations; original sales/recurrence SQL oracles remain unchanged. This establishes masked fixture compatibility, not a live bank connector or a migration of existing pi-server consumers. Available bank funds and missing debtor residuals remain unknown. Daily grouped positive stock maxima remain distinct from physical SKU observations and reconstructed estimates.
