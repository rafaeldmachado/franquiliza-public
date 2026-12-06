# Data model — UML

This documents the implemented model at Alembic revision **0011**.

Sources: [platform tables](../backend/app/db.py), [ERP tables](../backend/app/erp_models.py), [bank tables](../backend/app/bank_models.py), [policy schemas](../backend/app/integrations/policies.py), [extension envelopes](../backend/app/integrations/extensions.py), and [reporting views](../backend/app/integrations/reporting.py). See [ERP semantics](ERP.md) and [pi-server/Grafana compatibility](PI-SERVER-COMPATIBILITY.md) for behavior and consumer boundaries.

## Reading the UML

- Every `table` class is a physical table; the adjacent note supplies its SQL name. `Scope` and `Canonical` are implementation mixins, with their fields physically repeated in each concrete table. They are not additional tables or SQL inheritance hierarchies.
- `?` means SQL nullable. Each table's `id` is its primary key, including inherited canonical IDs. IDs are stored as strings; external IDs are opaque and never globally unique by themselves.
- Table `Decimal` columns use PostgreSQL `NUMERIC(28,8)` (bank store-allocation fractions use `NUMERIC(12,10)`); reporting expressions use derived `numeric` values. `Instant` is a timezone-aware timestamp, and reporting `BigInteger` fields are SQL counts. JSON and JSONB are distinguished. Currency columns use three-character strings.
- `<|--` denotes mixin inheritance. Solid associations denote foreign keys; the endpoint multiplicities describe the required/optional parent and the possible number of children. Dashed associations denote logical external references or derived/JSON relationships, without a foreign key.
- External references resolve within **connection + resource + external ID**. Their target can be absent; dashed `0..1` endpoints indicate an optional locally resolved object, even when the external ID itself is required. Never join a bare external ID across connections.

## Complete persisted model

The inherited scope associations stand for the tenant/store/connection foreign keys on every `Scope` descendant. Composite scope and lineage constraints are detailed below the diagram. Association arrows do not imply cascading deletion.

```mermaid
classDiagram
    direction TB

    class Scope {
        <<mixin>>
        String tenant_id
        String store_id
        String connection_id
    }
    class Canonical {
        <<mixin>>
        String id
        JSONB attributes
        JSONB references
        Instant updated_at
    }
    class Tenant {
        <<table>>
        String id
        String name
        JSON modules
    }
    note for Tenant "tenants"
    class Store {
        <<table>>
        String id
        String tenant_id
        String name
        String slug
        String? storefront_brand_id
        String timezone
        JSON settings
    }
    note for Store "stores"
    class Membership {
        <<table>>
        String id
        String subject
        String name
        String tenant_id
        String? store_id
        String role
        JSON permissions
        String? erp_user_key
        Boolean active
    }
    note for Membership "memberships"
    class Record {
        <<table>>
        String id
        String tenant_id
        String store_id
        String kind
        String source_id
        JSON data
        Instant updated_at
    }
    note for Record "records"
    class Event {
        <<table>>
        String id
        String tenant_id
        String store_id
        String subject
        String kind
        JSON data
        String idempotency_key
        Instant created_at
    }
    note for Event "events"
    class Connection {
        <<table>>
        String id
        String tenant_id
        String store_id
        String provider
        String branch_id
        String credentials
        Boolean paused
        String status
        Integer interval_seconds
        JSON config
        JSON checkpoints
        Instant? last_sync
    }
    note for Connection "connections"
    class OAuthState {
        <<table>>
        String id
        String connection_id
        Instant created_at
    }
    note for OAuthState "oauth_states"
    class Job {
        <<table>>
        String id
        String connection_id
        String resource
        Instant? lease_until
        String status
        Integer attempts
        Instant available_at
        Instant? started_at
        Instant? finished_at
        Integer rows
        String? error
    }
    note for Job "jobs"
    class SourceRecord {
        <<table>>
        String id
        String resource
        String external_id
        JSONB payload
        String payload_hash
        Instant? source_updated_at
        Instant observed_at
        Integer schema_version
        Integer mapping_version
        String? mapping_error
    }
    note for SourceRecord "erp_source_records"
    class SourceRevision {
        <<table>>
        String id
        String source_id
        String payload_hash
        JSONB payload
        Instant observed_at
    }
    note for SourceRevision "erp_source_revisions"
    class Product {
        <<table>>
        String name
        String? sku
        String? barcode
        String? unit
        Boolean? active
        String? stock_control
        String? parent_external_id
        String? reference
        String offering_type
        String tracking_mode
        JSONB variant_attributes
        JSONB classifications
        Boolean? saleable
        Boolean? is_parent
        Instant? created_at
    }
    note for Product "erp_products"
    class Party {
        <<table>>
        String name
        String? tax_id
        JSONB roles
    }
    note for Party "erp_parties"
    class Location {
        <<table>>
        String name
        String? tax_id
        String location_type
    }
    note for Location "erp_locations"
    class Document {
        <<table>>
        String kind
        String? operation
        String direction
        String status
        String? source_status
        String? number
        Date? business_date
        Instant? occurred_at
        String currency
        Decimal? total
        Decimal? discount
        Decimal? tax
        String? party_external_id
        String? location_external_id
        String? fiscal_key
    }
    note for Document "erp_documents"
    class DocumentLine {
        <<table>>
        String id
        String document_id
        String line_key
        String? product_external_id
        String? description
        String? unit
        Decimal? quantity
        Decimal? unit_price
        Decimal? total
        Decimal? discount
        Decimal? cost
        String? seller_external_id
        JSONB attributes
        JSONB references
    }
    note for DocumentLine "erp_document_lines"
    class InventoryBalance {
        <<table>>
        String product_external_id
        String location_external_id
        String balance_type
        Date? as_of
        Decimal? on_hand
        Decimal? reserved
        Decimal? in_transit
        Decimal? available
        Decimal? minimum
        Decimal? maximum
    }
    note for InventoryBalance "erp_inventory_balances"
    class Reservation {
        <<table>>
        String product_external_id
        String location_external_id
        Decimal quantity
        Boolean active
        Boolean deleted
        Instant? expires_at
    }
    note for Reservation "erp_reservations"
    class PriceList {
        <<table>>
        String name
        Boolean active
        Boolean available
        Boolean deleted
        Boolean promotional
        Boolean permanent
        Integer priority
        Instant? valid_from
        Instant? valid_until
        JSONB location_ids
        JSONB customer_classes
    }
    note for PriceList "erp_price_lists"
    class Price {
        <<table>>
        String product_external_id
        String price_list_external_id
        String currency
        Decimal? amount
        Boolean? active
    }
    note for Price "erp_prices"
    class PricingRule {
        <<table>>
        String rule_type
        String name
        Boolean? active
        Instant? valid_from
        Instant? valid_until
        JSONB definition
    }
    note for PricingRule "erp_pricing_rules"
    class Obligation {
        <<table>>
        String direction
        String? party_external_id
        String? location_external_id
        String? document_number
        Integer? installment_number
        Integer? installment_count
        Date? issued_on
        Date? due_date
        String currency
        Decimal principal
        Decimal? settled_amount
        Decimal? outstanding
        String status
    }
    note for Obligation "erp_obligations"
    class Payment {
        <<table>>
        String direction
        String currency
        Decimal amount
        Instant? occurred_at
        String status
        String? method
        String? account_external_id
        String? party_external_id
    }
    note for Payment "erp_payments"
    class Settlement {
        <<table>>
        String id
        String obligation_id
        Date? settled_on
        Decimal? amount
        String? payment_id
        Decimal? principal_amount
        Decimal? interest_amount
        Decimal? discount_amount
        Decimal? fee_amount
        JSONB composition
        JSONB attributes
    }
    note for Settlement "erp_settlements"
    class PaymentComponent {
        <<table>>
        String id
        String obligation_id
        String component_key
        String kind
        String method
        Decimal? gross
        Decimal? net
        Date? scheduled_on
        Integer? installment_number
        Integer? installment_count
        JSONB references
        JSONB attributes
    }
    note for PaymentComponent "erp_payment_components"
    class FinanceEntry {
        <<table>>
        String id
        String tenant_id
        String store_id
        String entry_type
        String direction
        String currency
        Decimal amount
        Date business_date
        String description
        String status
        String? external_reference
        JSONB attributes
        Instant updated_at
    }
    note for FinanceEntry "erp_finance_entries"
    class SyncStream {
        <<table>>
        String id
        String resource
        Instant? watermark
        Instant? cycle_started_at
        JSONB cursor
        Integer offset
        String status
        Instant next_poll_at
        Instant? last_success_at
        Integer rows
        String? error
        String? last_page_hash
        Integer quarantine_count
    }
    note for SyncStream "erp_sync_streams"
    class WebhookSubscription {
        <<table>>
        String id
        String event
        String? remote_id
        String secret_hash
        String encrypted_secret
        String callback_base
        String status
        Instant available_at
        Integer attempts
        String? error
        Instant? registered_at
        Instant? last_received_at
    }
    note for WebhookSubscription "erp_webhook_subscriptions"
    class WebhookInbox {
        <<table>>
        String id
        String subscription_id
        String object_path
        String event_type
        JSONB payload
        Integer generation
        Integer processed_generation
        String status
        Integer attempts
        Instant available_at
        Instant? lease_until
        Instant received_at
        Instant? processed_at
        String? error
    }
    note for WebhookInbox "erp_webhook_inbox"
    class WebhookReceiptCounter {
        <<table>>
        String subscription_id
        String outcome
        Integer http_status
        BigInteger count
        Instant first_received_at
        Instant last_received_at
    }
    note for WebhookReceiptCounter "erp_webhook_receipt_counters; composite PK subscription_id + outcome; no request bodies or secrets"
    class RateLimit {
        <<table>>
        String id
        Instant next_request_at
        Instant? blocked_until
    }
    note for RateLimit "erp_rate_limits"

    %% Implementation inheritance; inherited fields exist on concrete tables.
    Scope <|-- Canonical
    Scope <|-- SourceRecord
    Scope <|-- SourceRevision
    Canonical <|-- Product
    Canonical <|-- Party
    Canonical <|-- Location
    Canonical <|-- Document
    Scope <|-- DocumentLine
    Canonical <|-- InventoryBalance
    Canonical <|-- Reservation
    Canonical <|-- PriceList
    Canonical <|-- Price
    Canonical <|-- PricingRule
    Canonical <|-- Obligation
    Canonical <|-- Payment
    Scope <|-- Settlement
    Scope <|-- PaymentComponent
    Scope <|-- SyncStream
    Scope <|-- WebhookSubscription
    Scope <|-- WebhookInbox
    Scope <|-- WebhookReceiptCounter

    class BankBalanceFeed {
        <<table>>
        String id
        String tenant_id
        String store_id
        String item_id
        String provider
        String label
        String? account_suffix
        Timestamp? certificate_expires_at
        String? credentials
        Timestamp? next_poll_at
        Timestamp? last_sync_at
        String? error
    }
    note for BankBalanceFeed "bank_balance_feeds"
    class BankAccount {
        <<table>>
        String id
        String tenant_id
        String provider
        String? external_reference
        String label
        String currency
        String account_type
        JSONB attributes
    }
    note for BankAccount "erp_bank_accounts"
    class BankAccountAllocation {
        <<table>>
        String id
        String tenant_id
        String account_id
        String store_id
        Decimal_12_10 fraction
    }
    note for BankAccountAllocation "erp_bank_account_allocations"
    class BankStatement {
        <<table>>
        String id
        String tenant_id
        String account_id
        String content_hash
        Date coverage_start
        Date coverage_end
        Boolean complete
        Instant observed_at
        JSONB payload
    }
    note for BankStatement "erp_bank_statements"
    class BankTransaction {
        <<table>>
        String id
        String tenant_id
        String account_id
        String statement_id
        String external_reference
        Date booked_on
        Date? value_on
        Decimal_28_8 signed_amount
        String status
        String? category
        String? reversal_of_id
        JSONB attributes
        Instant observed_at
    }
    note for BankTransaction "erp_bank_transactions"
    class BankBalanceObservation {
        <<table>>
        String id
        String tenant_id
        String account_id
        Instant as_of
        String kind
        Decimal_28_8 amount
        String position
        Boolean? includes_credit_limit
        Boolean confirmed
        String external_reference
        Instant observed_at
        JSONB attributes
    }
    note for BankBalanceObservation "erp_bank_balances"
    class BankReconciliation {
        <<table>>
        String id
        String tenant_id
        String store_id
        String account_id
        String transaction_id
        String? payment_id
        String? payment_component_id
        Decimal_28_8 amount
        String status
        String method
        String? confirmed_by
        Instant? confirmed_at
    }
    note for BankReconciliation "erp_bank_reconciliations"
    class InventoryAggregate {
        <<table>>
        String location_external_id
        String grain_key
        JSONB dimensions
        Date as_of
        String statistic
        String quantity_kind
        Decimal_28_8 quantity
        String? unit
    }
    note for InventoryAggregate "erp_inventory_aggregates"
    Canonical <|-- InventoryAggregate

    %% Database foreign keys, including common inherited associations.
    Tenant "1" --> "0..*" Store : tenant_id
    Tenant "1" --> "0..*" Membership : tenant_id
    Store "0..1" --> "0..*" Membership : store_id
    Tenant "1" --> "0..*" Record : tenant_id
    Store "1" --> "0..*" Record : store_id
    Tenant "1" --> "0..*" Event : tenant_id
    Store "1" --> "0..*" Event : store_id
    Tenant "1" --> "0..*" Connection : tenant_id
    Store "1" --> "0..*" Connection : store_id
    Tenant "1" --> "0..*" Scope : inherited tenant_id
    Store "1" --> "0..*" Scope : inherited store_id
    Connection "1" --> "0..*" Scope : inherited connection_id
    Connection "1" --> "0..*" OAuthState : connection_id
    Connection "1" --> "0..*" Job : connection_id
    SourceRecord "1" --> "0..*" SourceRevision : source_id
    SourceRecord "1" --> "0..*" Canonical : shared source id
    Document "1" --> "0..*" DocumentLine : document_id
    Obligation "1" --> "0..*" Settlement : obligation_id
    Payment "0..1" --> "0..*" Settlement : payment_id
    Obligation "1" --> "0..*" PaymentComponent : obligation_id
    Tenant "1" --> "0..*" FinanceEntry : tenant_id
    Store "1" --> "0..*" FinanceEntry : store_id
    WebhookSubscription "1" --> "0..*" WebhookInbox : subscription_id
    WebhookSubscription "1" --> "0..*" WebhookReceiptCounter : subscription_id + connection_id

    Store "1" --> "0..*" BankBalanceFeed : store_id + tenant_id
    BankBalanceFeed "0..1" ..> "0..*" BankAccount : attributes.balance_feed_id
    Tenant "1" --> "0..*" BankAccount : tenant_id
    Tenant "1" --> "0..*" BankAccountAllocation : tenant_id
    Tenant "1" --> "0..*" BankStatement : tenant_id
    Tenant "1" --> "0..*" BankTransaction : tenant_id
    Tenant "1" --> "0..*" BankBalanceObservation : tenant_id
    Tenant "1" --> "0..*" BankReconciliation : tenant_id
    Store "1" --> "0..*" BankAccountAllocation : store_id
    BankAccount "1" --> "0..*" BankAccountAllocation : account_id
    BankAccount "1" --> "0..*" BankStatement : account_id
    BankAccount "1" --> "0..*" BankTransaction : account_id
    BankStatement "1" --> "0..*" BankTransaction : latest statement_id
    BankAccount "1" --> "0..*" BankBalanceObservation : account_id
    BankTransaction "0..1" --> "0..*" BankTransaction : reversal_of_id
    BankTransaction "1" --> "0..*" BankReconciliation : transaction_id
    BankAccountAllocation "1" --> "0..*" BankReconciliation : account store tenant
    Payment "0..1" --> "0..*" BankReconciliation : payment_id XOR component
    PaymentComponent "0..1" --> "0..*" BankReconciliation : payment_component_id XOR payment
    Location "0..1" ..> "0..*" InventoryAggregate : location_external_id

    %% Optional local resolution of external identities; no SQL foreign keys.
    Product "0..1" ..> "0..*" Product : parent_external_id
    Product "0..1" ..> "0..*" DocumentLine : product_external_id and resource
    Party "0..1" ..> "0..*" DocumentLine : seller_external_id
    Party "0..1" ..> "0..*" Document : party_external_id
    Location "0..1" ..> "0..*" Document : location_external_id
    Product "0..1" ..> "0..*" InventoryBalance : product_external_id
    Location "0..1" ..> "0..*" InventoryBalance : location_external_id
    Product "0..1" ..> "0..*" Reservation : product_external_id
    Location "0..1" ..> "0..*" Reservation : location_external_id
    Product "0..1" ..> "0..*" Price : product_external_id and resource
    PriceList "0..1" ..> "0..*" Price : price_list_external_id
    Location "0..*" ..> "0..*" PriceList : location_ids eligibility
    Party "0..1" ..> "0..*" Obligation : party_external_id
    Location "0..1" ..> "0..*" Obligation : location_external_id
    Party "0..1" ..> "0..*" Payment : party_external_id
    SourceRecord "0..1" ..> "0..*" Payment : cash account external reference
    Document "0..*" ..> "0..*" Document : related order movement fiscal references
    Document "0..*" ..> "0..*" Obligation : qualified provision reference
    Job ..> SyncStream : connection_id and resource
    WebhookInbox ..> SyncStream : wakes reconciliation streams
    Connection ..> RateLimit : configured shared egress group
```

### Keys and enforced invariants

Every concrete canonical table has at most one row per source ID. A source can have no projection, and the database does not enforce mutual exclusivity between different projection tables. `SourceRecord → Canonical` therefore has aggregate `0..*` multiplicity, with `0..1` per concrete projection type.

| Constraint | Enforced behavior |
| --- | --- |
| Shared scope | All `Scope` descendants reference `(connection_id, tenant_id, store_id)` on `Connection`; the individual tenant/store/connection foreign keys also exist. |
| Canonical lineage | All `Canonical` descendants reference `(id, connection_id)` on `SourceRecord`, in addition to the single-column source ID foreign key. |
| Revision lineage | `SourceRevision(source_id, connection_id)` references the same source/connection. |
| Child lineage | `DocumentLine(document_id, connection_id)`, `Settlement(obligation_id, connection_id)`, `Settlement(payment_id, connection_id)`, `PaymentComponent(obligation_id, connection_id)`, and `WebhookInbox(subscription_id, connection_id)` reference matching parent connections. |
| Delete cascades | Deleting a document cascades to its lines. Deleting an obligation cascades to its settlements and payment components. Other displayed relationships have no declared delete cascade. |
| Source revisions | Unique payload hashes per source preserve distinct observed payloads, not a duplicate history row for every observation. |
| Job concurrency | A partial unique index permits at most one pending/running job per `(connection_id, resource)`; completed/failed history remains possible. |
| Nullable membership scope | A null `Membership.store_id` means tenant-level membership. PostgreSQL's ordinary nullable unique constraint does not prohibit duplicate null-store memberships. |

Additional unique and check constraints from SQLAlchemy metadata:

| Table | Unique keys beyond its primary key | SQL checks |
| --- | --- | --- |
| `stores` | `(slug)`, `(id, tenant_id)` | — |
| `memberships` | `(subject, tenant_id, store_id)`, `(tenant_id, store_id, erp_user_key)` | ERP links require a store and a non-owner role. Unlinked memberships are active. |
| `records` | `(tenant_id, store_id, kind, source_id)` | — |
| `events` | `(tenant_id, idempotency_key)` | — |
| `connections` | `(id, tenant_id, store_id)` | — |
| `erp_source_records` | `(connection_id, resource, external_id)`<br>`(id, connection_id)` | — |
| `erp_source_revisions` | `(source_id, payload_hash)` | — |
| `erp_documents` | `(id, connection_id)` | `direction IN ('inbound','outbound','none')` |
| `erp_document_lines` | `(document_id, line_key)` | — |
| `erp_obligations` | `(id, connection_id)` | `direction IN ('receivable','payable')` |
| `erp_payments` | `(id, connection_id)`, `(id, tenant_id)`, `(id, store_id, tenant_id)` | `direction IN ('incoming','outgoing')` |
| `erp_sync_streams` | `(connection_id, resource)` | — |
| `erp_webhook_subscriptions` | `(connection_id, event)`<br>`(id, connection_id)` | — |
| `erp_webhook_inbox` | `(subscription_id, object_path, event_type)` | — |

Tenant row policies apply to ERP tables except the global `RateLimit`, as well as `Record` and `Event`. Platform tables use explicit API scope predicates. These authorization rules are separate from UML cardinality. `Job` and `OAuthState` derive scope through their connection. `FinanceEntry` is tenant/store-scoped local data and has no ERP connection or fabricated source record.

### Domain meaning

| Classes | Meaning |
| --- | --- |
| `Product`, `Party`, `Location` | A commercial offering, person/organization with multiple roles, and business location. Goods, services, bundles, digital offerings and assets use open offering types, optional identifiers and generic facets. |
| `Document`, `DocumentLine` | Commercial intent, physical movement and fiscal evidence remain separate document kinds. Orders, purchases, quotes, inbound/outbound movements, returns, adjustments, invoices and cash reconciliations are not additional interchangeable sales. |
| `InventoryBalance`, `Reservation` | Historical physical balances and current operational balances are separate observations. On-hand, reserved, transit, available and min/max differ; quantities may be fractional or negative. Non-stock services require no inventory row. |
| `PriceList`, `Price`, `PricingRule` | Price eligibility, product price observations and conditional/calculated definitions. A retained rule is not an automatically executed pricing engine. |
| `Obligation`, `Settlement`, `Payment`, `PaymentComponent` | Receivable/payable installments; settlement allocations or reported aggregates; actual money movements; and reported tenders/expected card receipts. An expected receipt or offset does not create a cash payment. |
| `Record`, `Event`, `FinanceEntry` | Replaceable operational/editorial state and local policies; append-only operational/audit events; and local/manual finance or bank-import entries. ERP refreshes preserve local policy. |
| `Connection`, `SyncStream`, `Job`, `OAuthState` | Provider authorization/company binding, independent resource progress, leased work and one-use OAuth state. Connection checkpoints remain a legacy JSON field; resumable resource progress lives in `SyncStream`. |
| `WebhookSubscription`, `WebhookInbox`, `WebhookReceiptCounter`, `RateLimit` | Remote event contracts and protected callback capabilities; durable coalesced notifications with generation/lease tracking; bounded counts of accepted/ignored/rejected calls; and shared egress throttling. Ingress metrics contain no request bodies or secrets, and only verified callback capabilities are attributed to a subscription. Inbox notifications trigger authoritative ERP reads rather than becoming business facts. |

For concrete payment timing, cancellation behavior, purchase/snapshot semantics and the franchise's **troca externa** purchase → customer advance → new-sale flow, see [operational flows and current gaps](ERP.md#operational-flows-and-current-gaps). The banking extension below models reconciliation evidence; automatic matching/settlement is not implemented. A complete customer-credit lifecycle remains open. The shared CRM contact journal is documented at the end of this file.

OAuth-first onboarding adds no tables: a connection has an empty `branch_id` until an authorized active store is selected, and open status values track authorization/selection. Its trusted source display name lives in `config.source.branch_name`. `OAuthState.id` has an ERP-specific nonce namespace so the shared `/auth/callback` can route it independently of Keycloak sign-in; the server validates the full state. See [connection setup](ERP.md#oauth-first-connection-setup).

## Extensible JSON and local policy UML

The classes below are **embedded JSON value objects**, not new SQL tables. `Product.variant_attributes` and `classifications` describe arbitrary industries. `Canonical.attributes.extensions` maps a namespace to a validated `{schema_version, data}` envelope. `Canonical.references` maps semantic roles to qualified external references; raw provider details remain available in source payloads.

Typed local policies are stored in `Record.data`, selected by `Record.kind`; storefront settings are also copied to `Store.settings.storefront`. Schedule snapshots contain server-added `profile_name` and `config`, preserving the selected profile even after it changes. Their links are validated in application code, not database foreign keys.

```mermaid
classDiagram
    direction TB
    class Canonical {
        <<mixin>>
        JSONB attributes
        JSONB references
    }
    class Product {
        <<table>>
        JSONB variant_attributes
        JSONB classifications
    }
    class VariantAttribute {
        <<valueObject>>
        String key
        JSONValue value
    }
    class Classification {
        <<valueObject>>
        String scheme
        String? code
        String? name
    }
    class ExternalReference {
        <<valueObject>>
        String resource
        String external_id
    }
    class Extension {
        <<validatedJSON>>
        Integer schema_version
        Dictionary data
    }
    class Record {
        <<table>>
        String kind
        JSON data
    }
    class Store {
        <<table>>
        JSON settings
    }
    class Timed {
        <<validatedJSON>>
        Instant starts_at
        Instant expires_at
    }
    class ParentDiscount {
        <<validatedJSON>>
        String reference
        Decimal percent
        String? reapplied_from
    }
    class ProductMedia {
        <<validatedJSON>>
        String reference
        Dictionary selector
        Array images
        String provenance
        Boolean approved
        Instant checked_at
    }
    class RankingConfig {
        <<validatedJSON>>
        Dictionary weights
        String algorithm
        Dictionary parameters
        Dictionary context
        Dictionary diversity_limits
        Dictionary extensions
    }
    class RankingProfile {
        <<validatedJSON>>
        String name
        RankingConfig config
        Boolean archived
    }
    class RankingSchedule {
        <<validatedJSON>>
        String profile_id
        Boolean canceled
    }
    class RankingScheduleSnapshot {
        <<storedJSON>>
        String profile_name
        RankingConfig config
    }
    class DailyTarget {
        <<validatedJSON>>
        Decimal daily_value
        Date valid_until
    }
    class IdentityLink {
        <<validatedJSON>>
        String connection_id
        String resource
        String external_id
        String subject
    }
    class StorefrontSettings {
        <<validatedJSON>>
        String display_name
        Boolean show_prices
        String? price_list_external_id
        String default_sort
        String greeting
        String? default_profile_id
        String catalog_profile
        Dictionary context
        Dictionary extensions
    }
    class Connection {
        <<table>>
        String id
    }
    class Membership {
        <<table>>
        String subject
    }

    Canonical <|-- Product
    Product "1" *-- "0..*" VariantAttribute : variant_attributes
    Product "1" *-- "0..*" Classification : classifications
    Canonical "1" *-- "0..*" Extension : attributes.extensions by namespace
    Canonical "1" *-- "0..*" ExternalReference : references by role
    Timed <|-- ParentDiscount
    Timed <|-- RankingSchedule
    RankingSchedule <|-- RankingScheduleSnapshot
    RankingProfile "1" *-- "1" RankingConfig : config
    RankingScheduleSnapshot "1" *-- "1" RankingConfig : immutable snapshot
    RankingConfig "1" *-- "0..*" Extension : extensions by namespace
    StorefrontSettings "1" *-- "0..*" Extension : extensions by namespace
    Record ..> ParentDiscount : kind parent_discount
    Record ..> ProductMedia : kind product_media
    Record ..> RankingProfile : kind ranking_profile
    Record ..> RankingScheduleSnapshot : kind ranking_schedule
    Record ..> DailyTarget : kind daily_target
    Record ..> IdentityLink : kind erp_identity_link
    Record ..> StorefrontSettings : kind storefront_settings
    Store ..> StorefrontSettings : settings.storefront
    RankingSchedule ..> RankingProfile : profile_id resolves Record.source_id
    IdentityLink ..> Connection : scoped connection_id
    IdentityLink ..> Membership : subject in tenant or store
    StorefrontSettings ..> RankingProfile : default_profile_id
    ProductMedia ..> Product : reference plus variant selector
    ParentDiscount ..> Product : family reference
```

An extension namespace uses a dotted name such as `food.traceability`, `services.booking` or `equipment.rental`; `schema_version` is a positive integer. The envelope validates shape/version, while its `data` remains industry-defined. All canonical projections share this extension point; document lines and payment components also have additive attributes/references. No apparel-specific columns or fixed industry SQL enums are introduced.

`RankingConfig.weights` supports arbitrary named factors; parameters/context/diversity limits carry industry rules as data. `ProductMedia.selector` matches any named variant dimensions. `catalog_profile=generic` is the default; `pi-apparel` is an optional presentation projection. The shared model does not implement booking, rental or other industry workflow engines merely by storing their details.

Other existing `Record`/`Event` payloads hold product publication, sale compatibility projections, queue state, shift state, monthly targets, attendance actions/corrections and audit events; these remain generic JSON rather than separate relational tables. Authentication subjects belong to the external identity provider; no local user/password table is implied.

## Reporting view UML

These are **derived PostgreSQL views**, not tables or additional sales/receipt records. Their fields are listed in full; nullable markers are omitted because expressions and outer joins determine view nullability. Both views use `security_invoker=true`; reads retain tenant/store scope. Grafana query families consume these facts rather than introducing another persistence model.

```mermaid
classDiagram
    direction LR
    class SalesFact {
        <<view>>
        String id
        String tenant_id
        String store_id
        String connection_id
        String external_id
        Date business_date
        Instant occurred_at
        String currency
        String number
        String status
        Boolean canceled
        String customer_external_id
        String seller_external_id
        String customer_name
        String seller_name
        Decimal commercial_net
        Decimal header_discount
        Decimal legacy_gross
        Decimal net_after_exchange_tenders
        Decimal advance_tender
        Decimal exchange_tender
        Decimal voucher_tender
        Decimal gift_tender
        Decimal legacy_bi_net
        Decimal freight
        Decimal units
        BigInteger line_count
        Decimal cost_total
        BigInteger unknown_cost_lines
        Decimal line_discount
        Decimal item_discount
        Decimal order_discount_allocated
        Decimal scheduled_gross
        Decimal scheduled_net
        Decimal card_fees
        Date first_receipt_on
        Date last_receipt_on
        String provision_external_id
        Instant observed_at
    }
    class ReceiptFact {
        <<view>>
        String id
        String tenant_id
        String store_id
        String connection_id
        String obligation_id
        String provision_external_id
        String party_external_id
        String direction
        String kind
        String method
        Date scheduled_on
        Integer installment_number
        Integer installment_count
        Decimal gross
        Decimal net
        Decimal fee
        JSONB references
    }
    class Document {
        <<table>>
    }
    class DocumentLine {
        <<table>>
    }
    class SourceRecord {
        <<table>>
    }
    class Party {
        <<table>>
    }
    class Obligation {
        <<table>>
    }
    class PaymentComponent {
        <<table>>
    }
    note for SalesFact "erp_reporting_sales"
    note for ReceiptFact "erp_reporting_receipts"
    SalesFact ..> Document : sales_order header
    SalesFact ..> DocumentLine : aggregate lines before joins
    SalesFact ..> SourceRecord : identity and healthy mappings
    SalesFact ..> Party : customer and seller labels
    SalesFact ..> Obligation : receivable provision group
    SalesFact ..> PaymentComponent : aggregate expected receipts
    ReceiptFact ..> PaymentComponent : reported component
    ReceiptFact ..> Obligation : provision and party
    ReceiptFact ..> SourceRecord : healthy obligation mapping
```

`commercial_net` and `legacy_bi_net` are explicit alternative order-based measures; they are not a fiscal revenue ledger. Expected card receipts remain distinct from settled cash. Quantity/PA aggregates require compatible units or an explicit conversion policy across industries. See [the audited dashboard families](PI-SERVER-COMPATIBILITY.md#grafana-all-23-panels-audited) for Grafana mappings.

## Shared ERP datasets

A share identifies the publisher connection and resource, with either a recipient connection or a brand as its audience. Routing requires a matching provider and verified upstream account. The publisher retains source IDs, evidence, revisions and the checkpoint. Store-facing directory views project the recipient scope so its ERP transactions resolve by external ID while the original source remains private. [Enrollment and recovery](runbooks/VAREJONLINE.md#share-the-milon-directory).

## Shared customer relationship journal

Logical records below reuse the existing `records`/`events` persistence; this revision adds no table or migration. Every reference includes tenant/store/connection. ERP facts remain immutable import evidence; a local contact never fabricates a sale or changes source consent.

```mermaid
classDiagram
    class Party {
        String id
        String tenant_id
        String store_id
        String connection_id
    }
    class ContactEvent {
        <<events kind crm.contact>>
        UUID event_id
        UUID contact_id
        UUID previous_event_id
        String connection_id
        String party_id
        String customer_external_id
        String seller_external_id
        Instant at
        Instant recorded_at
        String channel
        String outcome
        String next_action
        Instant next_at
        Boolean agreed
        String note
        Boolean void
        String reason
        String author
        String fingerprint
        String idempotency_key
    }
    class ContactProjection {
        <<records kind crm_contact>>
        String qualified_contact_key
        UUID latest_event_id
        JSON latest_contact_version
    }
    class CustomerContactState {
        <<records kind crm_customer_state>>
        String qualified_customer_key
        Instant last_at
        Instant next_at
        String next_action
        Boolean opt_out
        Boolean invalid_contact
        UUID contact_id
        UUID event_id
    }
    class Document {
        <<sales_order>>
        Date business_date
        Instant occurred_at
        Decimal source_net
        Decimal adjusted_net
    }
    class ObservedReturn {
        <<derived query>>
        UUID order_id
        UUID latest_eligible_contact_id
        Integer mature_window_days
        Decimal associated_order_value
    }
    Party "1" --> "0..*" ContactEvent : customer or responsible
    ContactEvent "0..1" --> "0..1" ContactEvent : revises, preserves original
    ContactEvent "1..*" --> "1" ContactProjection : latest version
    ContactProjection "0..*" --> "1" CustomerContactState : rebuild live queue state
    Document "1" --> "0..1" ObservedReturn : counted once
    ContactProjection "1" --> "0..*" ObservedReturn : latest actual contact before purchase
```

Contact writes require `bi_customers:write` and identity access in addition to topic access. Store locking serializes idempotency/revisions; `previous_event_id` detects concurrent edits. Opt-out, invalid contacts, shared pauses and agreed follow-ups affect the queue immediately from PostgreSQL, independently of DuckDB refresh. The historical relationship measure retains source net value to reproduce Milon; operational adjusted revenue remains a distinct measure. Return association is temporal, not causal; incomplete 30/60/90-day cohorts never form a mature conversion rate.

## Banking and physical inventory evidence · revision 0004

Bank accounts belong to a tenant independently of ERP connections. Store allocations are explicit fractions; the application locks the account and rejects a combined fraction above one. A shared account is never counted in full for every store. Composite foreign keys enforce account/tenant, store/tenant and reconciliation/payment store scope. `BankReconciliation` references exactly one Payment or PaymentComponent; confirmed rows require actor/time, positive amounts, and do not automatically settle receivables. Over-allocation/matching workflows remain unimplemented, so no heuristic matches are seeded.

Statements retain immutable raw imports and coverage/hash evidence; transaction identity is account + external reference. Replays do not duplicate transactions; corrected imports preserve old statements. A full snapshot omission marks `source_missing`, not a refund. An older import covered by a newer complete statement cannot replace the current projection. Capture timestamps alone do not create duplicate statement payloads.

Booked, available, blocked and credit-limit balances are different observations and are never added together. Opening/closing/intraday position and confirmation/provenance are explicit. Complete history declared by the owner permits a **zero-before-first-transaction booked reconstruction**; this remains unconfirmed and cannot imply available bank funds. Unknown account positions make consolidated cash unknown. Only deposit/cash account types feed cash totals. Bank transactions and expected ERP card receipts remain distinct; legacy duplicates are suppressed only by declared account aliases.

`InventoryBalance` stores actual SKU/location observations. `InventoryAggregate` stores facts whose grain is coarser, with arbitrary dimensions, statistic and quantity kind. A daily grouped maximum cannot masquerade as a SKU closing balance. DuckDB derives current stock health from physical positions, movements, known reference costs, compatible units and configurable policy once per generation. Missing FIFO layers, reservations or unit comparability stay unknown; negative positions survive. Reverse-movement historical estimates and current-reference-cost valuations are labeled estimates, not reconciled accounting stock.

All seven new tables have tenant row policies and remain read-only to the API database role. Raw statement payloads stay in PostgreSQL; DuckDB copies only scoped typed facts. Migration 0004 is additive and frozen; rollback requires a verified restore rather than destructive table drops. Fixture provenance (private fixtures, omitted from this snapshot) records the actual capture times and reconstruction limits.

## Storefront brands and managed assets

```mermaid
classDiagram
    class StorefrontBrand {
        String id
        String name
        JSON theme
        String asset_prefix
        Integer version
    }
    class StorefrontBrandChange {
        String brand_id
        Integer version
        String subject
        Instant created_at
    }
    class StorefrontProductAsset {
        String product_id
        String tenant_id
        String store_id
        String? source_url
        String? digest
        Bytes? content
    }
    class StorefrontAssetKey {
        String store_id
        String tenant_id
        String subject
        String digest
        Instant expires_at
    }
    StorefrontBrand "0..1" -- "0..*" Store : shared theme
    StorefrontBrand "1" -- "0..*" StorefrontBrandChange : append-only version audit
    Record "1" -- "0..1" StorefrontProductAsset : composite record scope
    Store "1" -- "0..1" StorefrontAssetKey : composite store scope
```

The physical tables are `storefront_brands`, `storefront_brand_changes`, `storefront_product_assets` and `storefront_asset_keys`. Asset and key rows have tenant row policies. Store assignment and image changes use the scoped audit events. Image content and its digest are committed together. A link-only row has a source URL and no bytes or digest. The credential table holds a hash of the active key. See [storefront operation and asset API](STOREFRONT.md).

`storefront_catalog_state` has one row per ERP store. The requested and published revisions indicate whether the variants and facet options are current. `storefront_catalog_variants` holds worker-built eligibility and browsing data, including product registration time, keyed by store and variant position. The API requests refreshes and reads published snapshots. The worker owns publication. `storefront_catalog_fields` records distinct ERP attribute and classification names per store for the configuration editor. The migration backfills field names and the ERP worker registers them during ingestion. All three tables enforce tenant row policies. [Refresh and rollout behavior](STOREFRONT.md#índice-de-leitura-da-vitrine).
