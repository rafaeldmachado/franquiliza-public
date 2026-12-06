# Store management

The owner workspace now includes **Equipe e acessos** and **Configurações**. They use the same Arc components and shared forms/status handling as the rest of the application.

## Team access

In **Equipe e acessos → Novo usuário**, enter a name, username, email and store role. A new account receives a 24-hour Keycloak link to verify the email and set a password. An existing account with a verified email keeps its username. **Vincular por identificador** still supports administrator-provisioned accounts. Use **Editar acesso** for additional permissions. Business-wide memberships are read-only here. Revocation removes store access and preserves attendance, shifts, queue history and audit events. [Keycloak setup](runbooks/KEYCLOAK.md#enable-tenant-invitations).

The API combines all applicable store/business grants before deciding between full and self-only access. Module entitlements also gate attendance and targets. The browser uses the effective grants from `/me` to select navigation and actions; API authorization remains authoritative. Delegated access administrators cannot grant permissions they do not hold or modify/revoke a more privileged member. Users cannot remove their own owner access through this screen.

### ERP users

On a connected Varejonline branch, use **Usuários do ERP → Ativar sincronização**. Select **Vincular acesso** for an active user and choose a Franquiliza username and store role. Franquiliza suggests the Varejonline username and sends a one-time setup link to the email on the associated Varejonline person record. The user chooses their own Franquiliza password and signs in with the username. If there is no valid address or several valid addresses, correct the Varejonline record and retry. You can also select an existing account at this store and keep its role and permissions. The roster refreshes about every 15 minutes by default and updates linked names. After a complete sync, inactive users and users who lose ERP access to the branch lose their linked store access. A later active roster restores a suspended link. Explicit revocation removes the link and requires a new approval. Independent store and business memberships remain effective.

The last complete roster remains in effect while the ERP is unavailable or the connection is paused. Use **Revogar acesso** if access must end before synchronization recovers. Owners are managed directly in Franquiliza. [Sync contract](ERP.md#erp-user-roster).

## Store details and monthly goals

Authorized users can update the public address, hours, WhatsApp number and Instagram handle. Store-local timezone is visible and remains administrator-configured.

Sales targets are stored separately by `YYYY-MM`. Dashboard goal comparison applies to periods inside a single month; cross-month selections explain why goal comparison is unavailable. The initial undated target is converted once to the store-local current month by the idempotent bootstrap migration. If an explicit target already exists for that month, the old record is retained as a legacy record and is not reused in future months.

## Scheduling

Managers/coordinators with shift-write permission can create drafts, edit existing shifts, publish/unpublish them, and cancel them with confirmation. Employees with self-access see only their own published, uncancelled shifts. Cancellation is soft and every change has an audit event. Updates/cancellations include the current version; stale changes return 409 rather than silently overwriting someone else's work.

Input and display use the store timezone rather than the browser timezone. Temporal rejects ambiguous or nonexistent local times. Server validation rejects invalid durations, breaks that consume the shift, inactive store members and overlapping shifts across the same business's stores. Tenant locks serialize cross-store scheduling changes. Weekly and special opening hours, dated employment, planned absences, minimum coverage, suggestions, scenarios and audited swaps are available in Escalas e presença. The dated measurements distinguish published schedules, original marks and append-only treatment. See [Brazilian rules, the kiosk and API](ATTENDANCE-BR.md).

## Lista da vez

In **Lista da vez → Configuração**, set the store-local restart hour and the position a seller returns to after a pause. Choose **Rodízio** to move the seller to the end after an outcome, or **FIFO** to keep the seller at the front. Each reason can inherit the strategy or override it. Each store sets which reasons count as success and whether each reason accepts an optional or required observation or disables the field. A reservation, for example, can count as success at one store and as unsuccessful at another. Existing reason lists become editable reasons on the new screen.

**Abrir tela da loja** opens the shared queue at `/lista-da-vez/<store-id>` in a separate tab. Turning off **Tela da loja habilitada** blocks shared sessions and leaves the authenticated **Fila** available. **Exibir no terminal de presença** adds the queue to the enrolled attendance terminal at `/registro/<store-id>`. The terminal then shows **Lista da vez** and **Presença** tabs. The blended queue requires both modules, the floor switch and the attendance terminal switch in **Escalas e presença → Terminal**. On the terminal, the enrolled device takes the place of the account that opens a floor session. The audit records the device name and the channel **Terminal de presença**. Revoking the device or turning off either switch ends terminal access to the queue.

Any account linked to the selected store can open its floor session when the queue module is enabled. The browser exchanges the Keycloak login for a store-only session, ends the Keycloak session and opens the floor view. The floor credential lasts up to 16 hours and ends immediately on explicit sign-out. Each use checks current membership and the module entitlement. Anyone at the shared screen can act for an eligible seller by selecting their name. The audit identifies the account that opened the shared session and the selected seller.

Check-ins join the end of the queue. Use **Pausar**, **Retomar** and **Fazer check-out** beside a seller. The outcome buttons apply to the first available seller. Enter an observation before clicking the outcome when needed. A required blank observation highlights the field and keeps the turn open. In the authenticated workspace, managers can operate the team's queue and sellers can act on their own turns. **Desfazer última ação** requires a reason and restores the previous queue state for the latest action of the current queue day. A reset, a configuration change or another queue action invalidates an older undo.

Open **Histórico do dia** on the shared floor or in the attendance terminal's **Lista da vez** tab. It shows the store's queue actions newest first, with the time, seller, action, origin and reversals. The day changes at the store's configured queue restart hour. Managers can review free-text observations and reversal reasons in the administrative **Histórico**.

**Fila** and **Dashboard → Relacionamento** show conversion, total and successful outcomes, and counts by reason for the selected calendar dates in the store's timezone. Conversion is successful outcomes divided by total recorded outcomes, excluding undone actions. The classification and label are recorded at the time of the outcome. Legacy sales count as success and legacy no-sale events appear under **Sem venda (histórico)** because their reason field could contain free text. Observations are available in **Histórico** to queue managers.

**Histórico** shows session activity, queue transitions, outcomes, overrides, reversals, resets and configuration changes. State changes and their append-only events commit together. A browser using an older configuration must reload before recording a new outcome. Existing queue records need no migration.

### Recorded end-to-end test

With frontend dependencies and the backend virtualenv installed, run `bash scripts/ci/queue-e2e.sh`. The script uses loopback ports, synthetic accounts, PostgreSQL 17 and real Keycloak. On Linux, install the Playwright browser with `npm --prefix frontend exec -- playwright install chromium`. The test covers reason setup, denied login, mobile registration with required observations, undo, pause and check-out, daily and administrative history, and conversion in both views. The four WebM recordings are under `frontend/test-results/queue/`. The blended terminal scenario in `npm --prefix frontend run test:workforce` covers daily history alongside presence.
