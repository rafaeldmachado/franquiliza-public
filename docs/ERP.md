# ERP integration and canonical model

Implemented provider: **Varejonline**. Omie, Bling and TOTVS Protheus were researched to test the model and adapter boundary; their connectors are not activated.

## Domain model

See the [complete Mermaid UML data model](DATA-MODEL.md) for every table, field, relationship, JSON policy and reporting view.

The relational core stores business facts, while JSONB attributes carry additive details. Adding a provider, tax, custom field, document subtype or pagination mechanism normally changes adapter code rather than tables. A new business invariant can still justify a migration.

| Core | Meaning |
| --- | --- |
| Offerings (`Product`), parties, locations | Goods, services, bundles, digital offerings and assets share identity/name, optional SKU/barcode/unit, parent/family, saleability and creation time. Open offering/tracking types, generic variant attributes and classification schemes replace industry-specific columns. Parties have multiple roles; locations can represent branches, warehouses or service sites. |
| Documents and lines | Separate orders, purchases, quotes, inbound/outbound movements, sales returns, stock adjustments and fiscal documents. Direction, dates, original status, amounts and lines are queryable columns. Taxes, fiscal models and payment composition extend through JSONB. |
| Inventory balances, reservations | Physical history and current operational balances remain separate. On-hand, reserved, transit, available and min/max have different meanings. Negative balances survive. |
| Obligations | Payable/receivable installments with principal, due date, counterparty, settlement and outstanding balance. Unknown amounts stay null. |
| Payments, settlements | Money movements and allocations/settlements are separate. Varejonline exposes a current settlement aggregate on each installment; the adapter does not fabricate independent cash events from it. The payment table is reserved for providers exposing actual payment identities. |
| Source records, revisions | Complete returned JSON, exact numeric values, namespaced external identity, content hash, provider modification time, observation time, schema/mapping versions and mapping errors. Distinct payload revisions are retained for replay. |

### Industry-neutral extensions

The core has **no color, size, collection, gender or season columns/enums**. `Product` means a commercial offering, including a service; SKU, barcode and inventory are optional. `offering_type` and `tracking_mode` are open strings, not database enums. This adapter maps Varejonline product/service resources to `good` and `service`. The documented product control methods map to `quantity`, `lot`, `serial` or `none`; missing/unknown methods remain `unknown`, and services use `none`. Future adapters must explicitly define their types rather than guess from names.

- `variant_attributes`: arbitrary dimensions such as voltage, capacity, roast, flavor, packaging, color or size. The adapter preserves the source labels; another adapter may map agreed dimensions to stable codes.
- `classifications`: `{scheme, code, name}` entries, for example equipment family, food group, menu, brand or apparel collection. Original hierarchy/attributes remain in the source and normalized attributes.
- `attributes`: additive business facts such as components/BOM, unit conversions, weights, dimensions, lots, serials, tax details and consent. Private operational attributes are never copied wholesale into the public catalog.
- `attributes.extensions`: namespaced, versioned industry or provider details. Each namespace contains `schema_version` and `data`; malformed envelopes are quarantined. New namespaces and versions do not change tables. Mapping-version changes plus retained sources allow backfills.

```json
{
  "food.traceability": {"schema_version": 1, "data": {"allergens": ["milk"], "shelf_life_days": 14}},
  "services.booking": {"schema_version": 2, "data": {"duration_minutes": 45, "required_resources": ["room", "practitioner"]}},
  "equipment.rental": {"schema_version": 1, "data": {"serial_tracking": true, "billing_period": "day"}}
}
```

The adapter also preserves [service duration, variable pricing and service tax classifications](https://github.com/Varejonline/api/wiki/GET-Servicos) and [lot/serial/non-stock control, expiry and custom product attributes](https://github.com/Varejonline/api/wiki/GET-Produtos). These describe data contracts, not implemented booking, FEFO, rental or recurring-billing engines. Typed inventory, document, obligation and payment semantics remain common to every industry. Franchise/store scope and connection lineage apply equally to retail, food, services and equipment businesses; franchisor/franchisee roles or royalty details can use parties, obligations and extensions. New behavior with relational constraints or high-volume query needs may merit a dedicated table/index later; JSONB is not a substitute for those invariants.

The default public catalog exposes `offeringType`, unit, parent, generic variants/classifications and exact decimal stock. Positive fractional quantities are sellable. Untracked services need no stock balance; they expose null stock with `availabilityMode=untracked`, without inventing capacity or a price. Optional store setting `catalog_profile=pi-apparel` projects the old apparel filter fields from generic attributes. Apparel vocabulary is confined to that consumer profile and the Varejonline adapter. Local ranking policies accept arbitrary factor names, algorithm parameters, diversity dimensions, context and versioned extensions; no fixed clothing seasons or six-factor requirement defines the platform.

The storefront does not require editorial publication. It uses the completed inventory sync for the store and its branch balance. The Milon preset applies the pi-server rules for whole pieces and brand eligibility. [Storefront availability and source differences](STOREFRONT.md#milon-e-regras-de-disponibilidade).

All imported rows include tenant, store and connection. Composite foreign keys enforce connection scope and source lineage. An external reference is qualified by its connection and resource; a missing target is allowed because permissions, backfill ordering and ERP retention can hide related records. Never join bare provider IDs across connections. Different connections remain separate observations; cross-provider entity matching is a later, explicit reconciliation step.

Amounts and quantities use `NUMERIC(28,8)` and Python `Decimal`; raw JSONB numbers retain decimal precision. Canonical API amounts are decimal strings. Currency is explicit; this adapter uses BRL. UTC timestamps and source business dates coexist, with Varejonline dates interpreted through `America/Sao_Paulo`, including historical daylight saving.

## Operational flows and current gaps

### Troca externa and the revenue measure

Business clarification from the franchise operator: an exchange of goods originally bought at another network store enters the receiving store as a **purchase/inbound inventory movement**, creates customer advance credit in Varejonline, and applies that credit to a normal new sale. In this workflow, `composicaoPagamento.valorAdiantamento` represents the external-exchange credit applied to the new sale.

`legacy_bi_net = valorLiquido - valorAdiantamento` is therefore the operator's **revenue excluding external exchanges**, rather than an unexplained legacy adjustment. Keep the full new-sale amount, credit applied and adjusted measure separately. For example, a R$150 sale using R$100 of external-exchange credit and R$50 Pix contributes R$50 to this measure. Cash timing remains a separate fact. The purchase/inventory leg must not also become a sales-return deduction against this store's original sales, because the original sale belonged to another store.

The formula already exists in the canonical BI queries; the existing application dashboard's compatibility projection still uses the commercial order total. Selecting this measure consistently across consumers remains work. Source payment composition retains the individual `adiantamentoId` applications; received/paid advances are currently raw-source streams. A typed customer-credit issuance/application lifecycle and explicit links to the inbound purchase and original network store are not implemented. Other businesses may use genuine advance payments: the generic core must not classify every advance as an external exchange without origin evidence or a configured business policy.

### Receivables and payment timing

`Obligation` represents an ERP receivable/payable installment: counterparty, principal, due date, outstanding amount and reported settlement. Customer debt and debt owed by a card operator are distinct obligations when the ERP exposes both. `PaymentComponent` records reported tender or an expected operator receipt; `Payment` is reserved for actual money movements. A settled customer title does not imply that the operator has paid the bank account.

| Method | Current normalized representation |
| --- | --- |
| Credit installments, e.g. D+30/D+60/D+90 | One expected card component per returned operator installment: scheduled date, installment/count, gross/net and reference to the operator's receivable. Each exposed operator title is also imported independently as an obligation. |
| Debit, e.g. D+1 | The same scheduled-card representation with the date returned by the ERP. Credit/debit classification is retained in source order payment composition but is not yet promoted into a dedicated normalized instrument field. |
| Pix | Reported Pix component, with settlement date from the installment and available source transaction details. It is not independently bank-reconciled cash. |
| Cash | Reported cash component at settlement date; a later cash-to-bank deposit would be a separate transfer, not another sale. |

The adapter imports actual scheduled dates instead of imposing D+30 or D+1 arithmetic. A settlement-calendar/rules engine, forecasts for missing schedules, bank matching, explicit fee adjustments/chargebacks, and a fully normalized credit/debit transaction lifecycle remain unimplemented. Reported gross minus net supports the current card-fee analysis; schedule totals must not be added to operator obligation totals as a second receivable. See the [vendor's installment/operator contract](https://github.com/Varejonline/api/wiki/GET-Contas-receber).

### Cancellations and purchases

Canceled documents retain their canonical amounts and lines with `status=canceled`; source revisions retain earlier payloads. Aggregate reports exclude canceled orders, while the older sale projection sets their contribution to zero. A return whose source object disappears can inherit cancellation from its associated inbound movement. A settlement reversal replaces the current settlement/components and can reopen the obligation; previous evidence survives in source revisions. This is a current-state model, not an immutable financial-event ledger: reports remove a canceled sale from its original business date, and no separate cancellation-date revenue reversal, automatic cash refund or guaranteed hard-delete tombstone is fabricated.

Purchases separate `purchase_order` intent, `inbound_movement` receipt, inbound fiscal document and payable installments. A purchase order alone does not increase inventory. Current balances are **persisted ERP snapshots**, and available quantity is calculated as on-hand minus reserved, then persisted. Historical balance rows retain the ERP reference date. Local stock is not rebuilt by summing every imported order/invoice/movement, and accounting cost valuation or a complete backfilled movement ledger is not implemented.

### Customers, active CRM and consumer parity

`Party` currently supplies customer identity/roles and imported contacts, addresses, birth date, dependents, classifications, consent flags and custom fields. Documents connect customers to purchase history, and scoped BI queries provide RFM/cohorts. External IDs resolve within their connection or its explicitly shared ERP dataset.

Active CRM needs additional first-class local entities: customer profiles with source-identity links, contact points and consent history, leads/opportunities with stages and owners, interactions, follow-up tasks, segments and conversion attribution. ERP imports must not overwrite local notes or activity. Storefront/physical-store visits, inquiries, quotes and lost opportunities supply the conversion denominator; sales alone cannot measure conversion. These entities, outreach execution and campaign automation are **proposed, not implemented**, and should not be hidden in an unrestricted ERP attributes bag.

The audited data layer supports the existing sales, receipt, customer-analysis and catalog foundations. All 23 Grafana panels have source/query-family mappings. Exact live parity and consumer migration remain pending. The storefront supports the pi-server ranking formula and campaign schedules. Detailed FastAPI routes and exports, manual payable and bank CRUD and SSE, full queue parity and the CRM/payment gaps above remain separate porting work. [Consumer audit](PI-SERVER-COMPATIBILITY.md#consumer-audit).

## Research and resulting decisions

Reviewed on 2026-11-17 using vendor documentation and published schemas.

| Provider | Verified contract | Consequence for our implementation |
| --- | --- | --- |
| [Varejonline](https://github.com/Varejonline/api/wiki) | OAuth, branch filtering, offset pagination, incremental modification filters; operational/fiscal/financial resources are distinct. | Adapter-specific scope/identity rules; independent streams; separate documents, stock and obligations. |
| [Omie OpenAPI](https://api.omie.com.br/docs/openapi.json) | ERP reads use POST with `call` and `param`. `ListarContasReceber`, `ListarContasPagar`, `ListarPedidos`, `ListarNF` and `ListarPosEstoque` cover the requested domains. Pagination/envelopes differ by service; stock supports local-stock selection. | Collection method and response envelopes belong to the adapter. A JSONB cursor supports page numbers and future cursors; location is not hardwired to a retail store. |
| [Bling OpenAPI/reference](https://developer.bling.com.br/referencia) | Products, deposits, stock balances, sales/purchase orders, payable/receivable titles and electronic fiscal documents have separate resources. Stock can be queried by product IDs and deposit; list/detail contracts differ. | Source identities are strings; adapters can hydrate details and batch product lookups. Fiscal documents do not become extra sales. |
| [TOTVS Protheus retail stock API](https://github.com/totvs/ttalk-standard-message/blob/master/jsonschema/apis/RetailStockLevel_v1_000.json), [retail orders](https://github.com/totvs/ttalk-standard-message/blob/master/jsonschema/apis/RetailSalesOrders_v1_000.json), [financial settlement schema](https://github.com/totvs/ttalk-standard-message/blob/master/jsonschema/schemas/AccountPayableDocumentDischarge_2_004.json) | Retail APIs and T-Talk schemas include company/branch identities. Financial messages distinguish titles, settlement identities, reversal sequences, currency/rates, interest, discounts and compensation. | Composite external keys stay opaque; original statuses/currency and settlement components remain extensible. An allocation is not automatically cash. |

The current [Omie authentication documentation](https://api.omie.com.br/docs#autenticacao) describes application Bearer tokens. Do not assume older app-key examples define the current contract. [Bling limits](https://developer.bling.com.br/limites) are per-account as well as per-IP, and date-range queries have a one-year ceiling. Those policies must be implemented in its future adapter, rather than copied from Varejonline. [TOTVS explicitly directs integrators to verify available APIs](https://centraldeatendimento.totvs.com/hc/pt-br/articles/36344589302807-Cross-Segmento-Backoffice-Linha-Protheus-SIGAATF-API-Como-consultar-as-APIs-disponiveis-para-uso); T-Talk schemas are not proof that a particular Protheus installation exposes every REST operation. Datasul financial APIs were not treated as Protheus endpoints.

Research fingerprints:

- Varejonline wiki Git revision: `f6f78b06b37f70cbe9feef347327b39825300aa7`.
- TOTVS T-Talk Git revision: `12404354656f3ed6aecde6bc68967b9a16230450`.
- Omie schema SHA-256: `b4d8051f24d41d704c072f7a5b23324925595b68c2a2e02893bd1a9e0fd57760`.
- Bling published schema SHA-256: `acadd51a045644fd8f87577f3f89cfdfaef9449c8372d93b78173f35536486bb` (`build/assets/openapi-CR5QY_N1.json` at review time).

## Varejonline coverage

The default manifest collects 40 resources, subject to the authorized account's permissions. Large backfills continue across bounded jobs.

| Area | Collected resources |
| --- | --- |
| Foundation | Branches, products, services, parties, sellers, categories, units |
| Inventory | Historical physical balances, current balances including reservations/transit/EPCs, reservations including inactive/deleted, adjustments, costs, EPC records |
| Commercial | Sales orders including payments and taxes, outbound/inbound movements, sales returns, purchase orders, quotes |
| Financial | Receivables/payables including settlement/accounting details, chart of accounts, accounting entries, cash accounts/balances/reconciliations, advances paid/received, bank slips, payment plans, card agreements, vouchers and their uses |
| Invoicing | Goods, service and utility invoices; consumer receipts; voided invoice-number ranges; authorized and cancellation XML where supported |
| Pricing | Price-list metadata, all discovered lists' product prices/history, promotions, calculated-price configurations and sale configurations |

Some resources are retained as complete source data without a dedicated canonical projection yet, including accounting entries, costs and voucher uses. Price-list headers and pricing rules have typed projections, with rule definitions retained for explicit interpretation. The `/erp/resources` endpoint reports which streams have typed projections.

Important provider semantics are implemented from their specific documentation:

- [Pagination](https://github.com/Varejonline/api/wiki/Pagina%C3%A7%C3%A3o-de-resultados): request at most 300 rows, advance the upstream offset by the requested page size, and stop only on an empty page. Short pages can occur before the end. Repeated pages stop with a diagnostic rather than looping forever.
- Caixa e contas and Adiantamentos pagos/recebidos can return HTTP 200 with `Content-Type: application/json` and a zero-byte body. These three lists treat that response as an empty page and complete the import. Malformed JSON still fails.
- [Incremental collection](https://github.com/Varejonline/api/wiki/Filtro-de-Data-Altera%C3%A7%C3%A3o): preserve the cycle's initial timestamp and publish its watermark only after the final page, with a five-minute overlap. Page data and cursor commit atomically.
- [Stock](https://github.com/Varejonline/api/wiki/GET-saldos-liquidos-mercadorias): current available quantity is projected as on-hand minus reservations; transit and thresholds do not increase availability. Physical history retains its product/branch/reference-day identity.
- [Returns](https://github.com/Varejonline/api/wiki/GET-devolucoes): ONLINE/OFFLINE returns use distinct ID sequences. Cancellation is reconciled through the associated inbound movement because the return endpoint deletes canceled returns. Return values retain their source meaning; no speculative return revenue total is invented.
- [Sales orders](https://github.com/Varejonline/api/wiki/GET-Pedidos): `valorTotal` is the discounted commercial total; `valorLiquido` additionally subtracts exchange tenders. The existing dashboard projection uses the former and zeroes canceled orders. It remains an order-based operational metric; it is not a net fiscal revenue ledger with returns recognized in their fiscal periods.
- [OAuth](https://github.com/Varejonline/api/wiki/OAuth-2.0): Bearer headers replace query-string credentials. One-use state, expiry, company binding, branch verification, encrypted credentials and immediately committed refresh-token rotation protect authorization.

## Operation and recovery

### Shared ERP datasets

An ERP connection can publish a supported resource to a storefront brand or a selected connection. The policy is per resource and the receiving connection must use the publisher's verified provider and upstream account. Unenrolled stores continue their own imports. Explicit connection policies take precedence over brand policies. Brand sharing follows the store's current brand assignment.

Franquiliza can share the complete Varejonline `terceiros` directory for Milon, including customers, suppliers and employees. It verifies the upstream account using the company identity returned during OAuth. The existing publisher keeps its rows and resumable checkpoint. Recipient stores skip the directory's polling, manual refresh and webhook registration. They read it with normal store permissions and use their own ERP connections for branch data. The seller roster, CRM events, sales and finance remain store-scoped. PostgreSQL persists the full directory once for new recipients. Store-level analytic snapshots copy the directory fields referenced by that store's documents, liabilities or contact history. [Varejonline OAuth](https://github.com/Varejonline/api/wiki/OAuth-2.0) · [Terceiros API](https://github.com/Varejonline/api/wiki/GET-Terceiros).

Varejonline also supports publishing `products` by brand. Recipient connections resolve the publisher’s canonical products under their own connection scope. Stock, prices, sales and uploads still come from the recipient branch. The storefront worker creates store-owned records for editorial descriptions and uploads for eligible shared SKUs. Both resources use the same verified-company routing policy. Each adapter declares the resources it can share.

Revision 0012 adds the share rules and verified upstream identity. Use the operator enrollment steps to activate sharing and reuse the existing import. [Varejonline setup](runbooks/VAREJONLINE.md#share-the-milon-directory).

### ERP user roster

Varejonline supports a paginated roster of active users and their permitted branches. An access administrator enables the `erp_users` resource from **Equipe e acessos**. The worker sends the bound branch and independently verifies each row's `ativo` and `idsEntidadesPermitidas` fields. It stores the ERP user ID, display name and username in store-scoped records. When an admin approves a new account, the API rechecks the user's active branch access through `usuarios/:id` and reads `emails` from the user's associated `terceiros/:id` under the same ERP connection. It requires one distinct valid address and sends the setup link through Keycloak. [Varejonline users](https://github.com/Varejonline/api/wiki/GET-Usuarios) · [Varejonline people](https://github.com/Varejonline/api/wiki/GET-Terceiros).

The existing ERP worker stages every full roster and publishes it only after an empty final page. A failed or malformed response preserves the previous roster and linked access. Retries start a fresh roster. An active user is eligible for approval only with a recent successful roster and a healthy connection. Synchronization reads the ERP and updates only approved Franquiliza links. [Admin flow](MANAGEMENT.md#erp-users).

### OAuth-first connection setup

See [Varejonline administrator setup](runbooks/VAREJONLINE.md) for DevCenter registration, platform credentials, safe activation and ERP user grants. The catalog shows instructions when platform configuration is incomplete.

Users start at `/integracoes`, choose Varejonline and authorize access in the ERP. They do not enter an ERP store identifier. After authorization, the app lists active stores permitted by that grant and asks which corresponds to the current Franquiliza store. Selection is revalidated against the ERP before the connection becomes runnable. Until then, `branch_id` is empty and the connection is `awaiting_authorization` or `branch_selection_required`; workers do not collect company data for it. Store identity becomes immutable after binding, and the same company/branch cannot be linked twice to the same Franquiliza store. A provisional grant can be canceled without changing an established connection.

The recommended production ERP callback is **`https://app.franquiliza.com.br/api/v1/oauth/varejonline/callback`**. It validates and consumes the stored nonce, exchanges the code server-side, then redirects to `/integracoes` for authorized-store selection. `VAREJONLINE_REDIRECT_URI` is passed unchanged to API and worker; provider registration, authorization and token exchange must use that exact URL. Deployment rendering never rewrites an existing value. New stacks and the local example default to the direct API endpoint; Keycloak keeps `/auth/callback`.

Existing installations explicitly using `/auth/callback` remain supported. ERP states have an unguessable `vo.` nonce; that frontend route forwards only the ERP namespace to the API while other states stay with the OIDC client. The server still validates the full stored nonce. This compatibility route is not needed for the direct API callback.

`/integracoes` groups the catalog into **ERPs** and **Bancos**. Each provider declares an `erp` or `bank` type and a local logo path. The ERP group offers Varejonline when platform credentials are configured and lists Omie, Bling and TOTVS Protheus as planned. Users with cash access can manage Banco Inter in Bancos. `/integracoes/saude` displays bound ERP connections, resource progress, errors, automatic updates and queue actions. Both pages require store-scoped `connections:write`. Configuration updates preserve the verified source name in `Connection.config.source`.

The catalog serves the providers’ official site icons locally. Omie’s icon is stored as PNG. The other files retain their published formats. [VarejOnline](https://varejonline.com.br/wp-content/uploads/2019/07/cropped-favico-192x192.png) · [Omie](https://www.omie.com.br/favicon-omie.ico) · [Bling](https://www.bling.com.br/wp-content/uploads/2026/07/cropped-bling_favicon-192x192.png) · [TOTVS](https://www.totvs.com/favicons/totvs-favicon-bg-light-192x192.png) · [Inter](https://www.inter.co/favicon.svg)

Endpoints: `GET .../integrations`, `POST .../integrations/varejonline/authorize`, `GET .../connections/{id}/branches?offset=0`, `POST .../connections/{id}/branch`, and `DELETE .../connections/{id}/onboarding` for provisional cancellation. The older explicit connection-creation endpoint remains for API compatibility; the product UI uses OAuth-first setup.


The existing PostgreSQL stack supplies the durable queue. SQLAlchemy batch upserts, SKIP LOCKED claims, leases and per-connection advisory locks let workers run different connections concurrently while serializing each connection's imports and token rotation. No network wait holds an ingestion transaction open. A job processes up to ten pages/approximately 90 seconds between pages, then yields. A single slow request/retry can extend that wall-clock budget. SIGTERM finishes the current page and stops.

The shared database throttle defaults to four requests/second per egress group, below the documented [30 requests/two seconds/IP](https://github.com/Varejonline/api/wiki/Limite-de-requisi%C3%A7%C3%A3o-(Rate-Limit)). A 429 blocks that group for at least 180 seconds or a longer Retry-After. Tenacity retries bounded transient read failures. After five durable attempts with backoff and jitter, the worker records the failed job and automatically schedules a new attempt from the saved cursor an hour later. HTTP 403 and 404 responses are rechecked daily. Revoked credentials require reconnection. Paused connections and disabled resources are excluded. Retry delays for rate limiting do not consume attempts. The scheduler also picks up previously failed streams that are already due, including individual fiscal files. This needs no migration.

Varejonline's **Plano de contas** list ends when it returns HTTP 400 with the exact JSON message “Não foram encontrados registros.” The worker completes the saved cycle and advances its watermark. Other accounting HTTP 400 responses remain errors. For **Arquivos fiscais**, the exact HTTP 400 responses for an invoice missing from DFe and a cancellation event without XML complete the file task as **Concluído sem XML**. The summary includes these tasks in `completed_count` and shows their subtotal as `without_xml_count`. The details show the reason and these tasks stop retrying. Other responses still follow normal error handling. Provider messages and fiscal access keys are excluded from job diagnostics. [Accounting API](https://github.com/Varejonline/api/wiki/GET-Contas-Cont%C3%A1beis-V2) · [Fiscal XML API](https://github.com/Varejonline/api/wiki/GET-XML-notas-mercadoria).

Revision **0013** reclassifies saved failures with those two provider-confirmed outcomes using existing stream and job records. Apply it with the normal pre-release backup. The revision preserves source data and historical jobs. Restoring the pre-release backup reverses the data update if necessary.

### Integration health summaries

`GET /stores/{store}/connections/{connection}/streams/summary` groups enabled streams in SQL **before pagination**. Individual invoice XML/cancellation downloads appear as one **Arquivos fiscais** row; per-price-table work appears as **Preços das tabelas**. Counts retain completed, pending, running, failed and warning states, including failures beyond the first detail page. Disabled streams retain their history in `/streams`. The UI opens details 25 at a time with `enabled_only=true` and supports `group=fiscal_files|price_items` and `issues_only=true`. Both endpoints require `connections:write` and validate tenant/store/connection scope.

The summary reports an active shared-gate `rate_limit.blocked_until`, otherwise null. A per-stream `rate_limited` error is historical until its retry succeeds, and does not by itself indicate a current provider block. Both stream endpoints include `next_retry_at` for eligible errors, using the earliest retry for a group. This is the first time the job may run, subject to the queue and provider cooldown. The gate coordinates Franquiliza API/workers sharing its database and egress key; other applications sharing the public IP remain outside this coordination.

Health requests `order=status` on both summary and individual-stream endpoints: failed → needs review → running → partial → pending → other (including **Concluído sem XML**) → completed, before pagination. Status cursors include priority and a stable resource/ID tie-breaker. Default API ordering remains compatible with existing callers. Status is live, so page membership can change as jobs complete; return to the first page for the current overview.

The webhook section separates contract registration from callback receipt and source processing. `GET .../webhooks` adds cumulative traffic totals and per-event counts, last attempts/rejections, safe rejection reasons/HTTP status, queue/failure counts, last processing time and retry time. Alembic **0005** adds bounded `erp_webhook_receipt_counters`: one atomic counter per subscription and fixed outcome, with scope/parent constraints and tenant row policies. Rejections are attributed only after verifying the callback capability, including malformed-body 422s; probes with unknown secrets/tenants are not attributed. No payload, object URL or token is stored in these counters. Counting begins after deployment, not retroactively. Counter-write failure is isolated by a savepoint so a notification can still be durably accepted. Apply migrations before API/worker replacement; the migration is additive and automatic destructive downgrade is refused. Preserve the pre-release backup; application rollback can retain the unused counter table.

HTTPX uses fixed HTTPS origins/paths, explicit timeouts and connection limits, no redirects or environment proxies, and a 32 MiB decoded response bound. Source URLs are never followed. Credential/body data is excluded from job diagnostics; OAuth access-log queries are redacted. Apply equivalent query redaction at the external reverse proxy. Raw/source reads require ERP administration; canonical reads require the separate `erp:read` grant. Database policies enforce tenant isolation and deny API writes to the imported core. Workers still use the existing trusted database role; a dedicated least-privilege worker role remains a deployment hardening task.

Malformed canonical records retain their source payload with a mapping error while healthy records continue. Canonical reads hide an outdated projection when its latest source is quarantined. Older timestamped evidence is archived without replacing newer state. Revision retention is currently indefinite: set an explicit operational retention policy and monitor storage before a large rollout.

Run `python -m app.migrate` before replacing API/worker containers. Alembic revision 0001 adopts the legacy schema; 0002 adds the integration core; 0003 adds generic offering facets, pricing/payment projections and webhook persistence. These changes preserve operational data and editorial settings. Migration tests rehearse a populated legacy database and repeat application. Downgrade requires a verified backup. Stop old workers before upgrade, because their original global advisory lock differs from the new per-connection locks.

In **Saúde das integrações**, select the Varejonline connection, open **Configurar escopo**, and choose the resources to import. Saving changes future collection and retains existing data and checkpoints. Administrators can also send `{"resources":[...]}` to the connection PATCH endpoint to change only the selected resources. `GET /api/v1/stores/{store}/erp/resources` lists the supported names.

Advanced configuration uses the existing connection PATCH endpoint:

```http
PATCH /api/v1/stores/{store}/connections/{connection}
Content-Type: application/json

{"interval_seconds":180,"config":{"resources":["products","inventory_current","sales_orders","receivables","payables","goods_invoices"],"initial_since":"2020-01-01T00:00:00-03:00","fetch_invoice_xml":true}}
```

Omitting `resources` selects the complete manifest. The default initial timestamp is 1900 to avoid silently cutting off history. Configure a narrower timestamp when desired. Nonincremental resources perform full paginated scans, generally hourly; costs are a bounded, nonpaginated provider response.

- `GET .../connections/{connection}/streams`: paginated progress, watermark, quarantine count and safe errors.
- `POST .../connections/{connection}/sync`: `{"resource":"products","full_refresh":true}` resets collection progress while retaining existing records. A normal retry retains the cursor. Removing a resource pauses collection; it does not erase retained data.
- `GET .../erp/{domain}`: paginated canonical products, parties, locations, documents/lines, inventory balances, reservations, obligations, payments, settlements, payment components, finance entries, prices, price lists and pricing rules. UUID `after` cursors and up to 200 results bound each read; document, direction, status and business-date filters are supported where applicable.
- `GET .../erp/sources/{id}`: authorized source detail and mapping diagnostics.
- `python -m app.integrations.replay --connection-id UUID [--resource products]`: rebuild projections from retained source JSON without ERP requests. Bump the adapter's mapping version when changing mapping semantics.

Transport settings: `ERP_PAGE_SIZE` defaults to **300**, the documented Varejonline maximum; explicit smaller overrides are retained and the worker clamps requests to 1–300. `ERP_PAGES_PER_JOB` remains 10, so a full-page turn can collect up to 3,000 records before yielding, subject to the existing time budget. Pagination advances the saved upstream offset by the requested size and continues through short pages until an empty response; an in-progress cursor at 1,000 resumes at 1,000 with the new size. The 32 MiB response limit and shared request throttle remain in force. Existing persistent `.env` files with `ERP_PAGE_SIZE=100` retain that override until deliberately changed; a new code default does not silently replace operator configuration. Larger pages reduce paginated request count but do not solve FIFO delays behind individual XML tasks.

Other transport settings: `ERP_REQUEST_INTERVAL_SECONDS`, `ERP_EGRESS_GROUP`, `ERP_MAX_RESPONSE_BYTES`. Replicas sharing one public IP must share the egress group and database. Rate limits across separate deployments/databases are not coordinated.

The worker runs **two slots by default**, configurable with `ERP_WORKER_CONCURRENCY` and bounded to 1–4. Different ERP connections can run concurrently; one connection remains serialized by its advisory lock, preserving token rotation, checkpoint and webhook/polling consistency. Within an account, ready operational jobs (including prices) alternate with individual fiscal-XML jobs whenever both exist. The last claimed job is read from indexed durable history under the account guard, so the policy also works after restarts and across replicas. Connection selection rotates toward the least recently served ready account. Scheduling inserts operational continuations ahead of XML discovery so a large attachment list cannot hide them behind the enqueue limit. A busy slot proceeds immediately; only idle/error turns wait up to five interruptible seconds. An active shared provider cooldown skips claims instead of cycling through and rescheduling every queued job. Existing queued work, source data and cursors remain intact. Revision 0005 also adds the job-history index used by these decisions; the shared request limit is unchanged.

## Validation boundary

Tests cover exact money, branches and tenant policies, read permissions, pagination/restarts, page failure, stale evidence, duplicate pages, independent/concurrent streams, lease recovery, settlement reversal, return cancellation, source quarantine, OAuth refresh/replay, response limits, shared throttling, bounded SQL counts and legacy migration. Provider responses use local fixtures; no live ERP authorization was performed. Before live use, validate OAuth state echo, permissions, each enabled endpoint's real response shape, stock/price rules, XML availability and return valuation against an authorized account.

## Webhooks and reconciliation

[Varejonline webhook notifications](https://github.com/Varejonline/api/wiki/Entenda-o-Webhook) are implemented for all 15 documented event families. Set `ERP_WEBHOOK_PUBLIC_BASE_URL` to the public HTTPS origin; the worker registers the applicable contracts automatically. Production deployment configuration supplies its application origin; previews leave it blank. Connection settings can disable webhooks or tune `reconciliation_seconds` (default 900). Missing configuration leaves polling operational. `GET .../connections/{connection}/webhooks` exposes safe subscription/queue state; `POST .../webhooks/retry` requests recovery.

The documented contract supplies object URLs and contract IDs, without an HMAC signing scheme. The receiver requires an unguessable callback capability and matching tenant, contract, event and permitted numeric object path; secrets are hashed/encrypted in storage and access-log paths are redacted. It persists a bounded inbox notification before acknowledging; only a subsequent authenticated ERP read can change canonical data. Supplied URLs are parsed against fixed origins/paths and never followed. Generation counters retain repeated identical notifications and notifications arriving during processing. Leases, retries and per-connection locks support recovery; independent polling reconciles missing events, uncovered resources and related stock/financial streams. Contract health checks recreate missing remote subscriptions. Historical hard deletions without a tombstone or linked cancellation remain a provider limitation.

Notification validation accepts additional provider metadata but discards it: only `object`, `webhookEvent`, `eventType` and `contractId` enter the inbox payload. Required fields, the 16 KiB body limit, callback capability, contract/event/type and object-origin/path validation still apply. Extra fields cannot supply tenant bindings or business data. Read-only monitoring on 2026-11-19 identified live `TERCEIROS` notifications with an extra `token: null` field; the former `extra="forbid"` setting rejected them before contract validation. Passive verification confirmed that their tenant, capability, active subscription, contract, event/type and object URL matched. A non-null extra token is also discarded, never used for authorization or stored. Active subscriptions alone do not establish successful delivery; verify HTTP acknowledgments, inbox processing and an authenticated source re-read after release.

Other researched providers remain adapter work: [Bling](https://developer.bling.com.br/webhooks) documents raw-body HMAC validation and a five-second acknowledgment; [Omie](https://api.omie.com.br/docs/webhooks) documents app/message identity and a seven-second acknowledgment. Their authenticity, retry and event semantics must be implemented in their own adapters. A universal webhook payload or an undocumented Protheus push capability is not assumed.

See [pi-server and Grafana compatibility](PI-SERVER-COMPATIBILITY.md) for the source audit, all 23 dashboard panels, runnable report families and consumer adaptation boundaries. Automated tests additionally cover generic food/equipment offerings, fractional inventory, non-stock services, namespaced extensions and opt-in apparel presentation.

## Banking evidence and stock materialization

[Revision 0004 UML](DATA-MODEL.md#banking-and-physical-inventory-evidence--revision-0004) adds independent BankAccount, explicit store fractions, immutable BankStatement, signed BankTransaction, typed BankBalanceObservation and proposed/confirmed BankReconciliation links to Payment or PaymentComponent. Bank evidence is not an ERP sale or receivable. A future Open Finance/Banco Inter adapter can use this core without provider-specific schema columns. This change provides the internal importer and fixture adapter, **not a running bank API connector or automatic reconciliation**.

Full history declared by the owner supports an unconfirmed booked-cash reconstruction with an explicit zero-before-first-transaction assumption. Available funds, holds and credit limits remain separate unknown observations. Corrections retain original statements; missing source rows do not invent refunds. Bank and ERP cash are never blindly summed. Composite tenant/account/store/payment constraints and row policies protect cross-source links; raw statements are not copied to DuckDB.

Physical SKU observations, coarse daily maxima and movement-derived estimates are distinct facts. InventoryAggregate preserves arbitrary grain/dimensions/statistics; it cannot become a fictitious SKU balance. The DuckDB generation materializes stock health from compatible units, known reference cost, observed FIFO layers and configurable age/coverage policy. Unknown layers/availability remain unknown, negative quantities survive, historical estimates are labeled. Fixture evidence (private fixtures, omitted from this snapshot) records source coverage and exact calculations.
