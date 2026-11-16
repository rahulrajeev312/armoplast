# Armoplast — Smart Estimation

Standalone Frappe app for **standard ERPNext v15**. It has no dependency on any other custom app.

**Flow:** Opportunity → products (scope, materials, operations, pricing) → saved/reviewed estimation → **one click** → a distinct Item + BOM per production scope and one draft Quotation linked to the Opportunity. The exact BOM is kept on every Quotation row, Sales Order row and Work Order.

Desk screen: **`/app/smart-estimation`** (workspace **Armoplast**, or *Opportunity → Create → Smart Estimation*).

---

## Screen guide (what the estimator gets)

- **Header:** Opportunity picker (searches only Opportunities you can read). Party, contact and dates appear compactly, with empty fields hidden. Enquiry notes and attachments sit behind a collapsible section. A single status badge reads `Draft · Rev 1`.
- **Revision timeline:** Rev 1 → Rev 2 → …, each with its Quotation and status, plus **Compare**, a side-by-side diff of price, qty, margin, materials and minutes.
- **Products table:**
  - Drag the ⋮⋮ handle (or Alt+↑/↓) to reorder; the Quotation keeps this order.
  - Click a thumbnail to enlarge the drawing.
  - "N issues" expands a row's problems.
  - A ⋯ menu per row: Duplicate, Save as Template, Open Item/BOM, Remove (with Undo).
  - Checkboxes enable **bulk actions**: Set Target Margin, Set Item Group, Duplicate, Remove.
  - Secondary columns fold away on laptops; on phones each row becomes a labelled card.
- **Totals panel (bottom bar):**
  - *Estimated cost*: raw materials (including wastage), operations, overhead and additional cost, and the total, each with its share of total cost.
  - *Quotation & profit*: quotation value, gross profit with GP %, margin (GP as a % of price) and markup (GP as a % of cost).
  - A proportional bar shows how the quotation value splits into materials, operations, other costs and profit.
  - Quoting below cost shows the profit in red with a warning.
  - The split is computed on the server and stored on the estimation (`total_material_cost`, `total_operation_cost`, `total_other_cost`, `markup_percent`), so the parts always add up to the total. The product editor's cost panel shows each component's share of that product's batch cost.
- **Add from Template / Past Product** (⋯ menu or empty state): searches saved templates and earlier quoted products, then copies the scope, materials and operations into a new line.
- **Product editor:**
  - Four collapsible sections with ✓ when complete, and a sticky navigation bar that highlights the section in view.
  - A drag-and-drop drawing zone (multiple files, first image becomes the cover, lightbox preview).
  - The material picker searches the configured Raw Material group first (or all items) and shows each item's UOM and price-list rate. Recently used materials appear as one-click pills.
  - Rate source badges: PL / VAL / LPR / MANUAL / MISSING, with the date on hover. ✎ switches a row to a manual rate.
  - Keyboard: Enter on a row's last field adds a row, Ctrl+Delete removes a row (with Undo), Ctrl+Enter saves.
  - The live cost panel adds **price history**: the same scope quoted before, and earlier quotes for this customer.
- **Generate:** a confirmation summary, then an in-page result panel with **Open Quotation / Print / Email**. Email opens the standard composer with the *Armoplast Quotation* PDF attached.
- **Linked Documents drawer:** Quotation, Items/BOMs, Sales Orders, Work Orders and revisions.
- **Safety:** leaving the page with unsaved changes keeps them as a draft automatically. Ctrl+S saves. One notification at a time.
- **Forms:**
  - *Opportunity → Connections* lists its estimations.
  - Quotation, Item and BOM show a "Created from Smart Estimation … (Rev n)" banner that links back and flags a newer revision.
  - The estimation list shows coloured statuses, the revision, GP %, and *Needs Attention* / *Mine* filters.
- **Print format** *Armoplast Quotation*: product image, scope and specs per line, totals and terms. Internal notes are excluded.
- Currency shows as `AED 1,234.00` (setting *Show Currency Code*). Works in light and dark themes and down to 390px wide.

## Estimation Pipeline Report (`/app/estimation-report`)

A management view of the whole pipeline: **Opportunity → Estimation → Quotation → outcome**. Open it from the Armoplast workspace or the Smart Estimation ⋯ menu.

**Columns:** Opportunity, Opportunity Created, Customer / Lead, Type, Sales Owner, Estimator, Estimation, Rev, Estimation Status, Quotation, Quotation Status, **Status**, **Cost**, **Quoting Price**, **Expected GP**, **Margin %**, Markup %, Materials Cost, Operations Cost, **Quotation Submitted**, **Days to Quote**, Valid Till, Notes. Bold columns are shown by default; use *Columns* to choose your own (remembered per user).

**Definitions**

| Term | Meaning |
|---|---|
| Opportunity Created | the Opportunity record's creation date |
| Quotation Submitted | when the Quotation was submitted (stamped by the app on submit, in `Quotation.armo_submitted_on`; older Quotations use their last-modified time) |
| Days to Quote | whole days from Opportunity Created to Quotation Submitted (blank until submitted) |
| Cost | estimated cost from the estimation (not realised cost) |
| Quoting Price | net total of the Quotation, before tax; the estimation total until a Quotation exists |
| Expected GP / Margin % | Quoting Price − Cost, and that as a % of Quoting Price. Markup % is GP as a % of Cost. |
| Status | Awaiting Estimate → Estimating → Quotation Draft → Quoted → Won / Lost / Expired / Cancelled (plus Revised for older revisions). *Won* = Ordered or Partially Ordered; *Expired* also applies when a Quoted quotation is past its valid-till date. |

A ≠ mark on the price means the Quotation price differs from the estimate. A ! on the margin means the Quotation has lines that were added by hand and carry no estimated cost, so the margin is overstated. Hover for the explanation.

**Period** (chips): Today, This Week, Last Week, This Month, Last Month, This Quarter, Last Quarter, This Year, Last Year, All Time, Custom. *Date based on* picks which date the period applies to: Opportunity Created (default), Estimation Created or Quotation Submitted. Weeks start on the day set in *System Settings → First Day of the Week*. Quarters and years are calendar quarters and years.

**Filters:** Company, Opportunity, Customer/Lead name, Type (Customer/Lead), Sales Owner, Estimator, Estimation Status, Quotation Status, multi-select Status chips (with live counts), Margin % range, Quoting Price range, Days-to-Quote range, free-text Search, *Latest revision only*, and *Include opportunities awaiting an estimate*. Filters apply as you type and are remembered per user.

**Summary cards** (click one to filter by it): Opportunities, Awaiting Estimate, Estimating, Quotation Draft, Quoted, Won (with win rate by count and by value), Lost/Expired/Cancelled, Expected Margin, Estimated Cost (split into materials and operations) and Avg Days to Quote (fastest and slowest). Each shows its count and amount.

**Export** (honours the current filters, sort and chosen columns):
- **Excel:** a *Pipeline Report* sheet (filters used, summary block, formatted table, `SUBTOTAL` totals row that follows Excel's own filtering, frozen header, auto-filter, landscape fit-to-width) and a *Filters* sheet.
- **PDF:** a landscape A4 report with the filters, summary cards, table with a repeating header, totals and page numbers. It uses ERPNext's standard PDF engine (`wkhtmltopdf`, the same one print formats use). If the server has no `wkhtmltopdf`, the PDF button opens a print-ready view in a new tab and the browser's **Save as PDF** produces the same layout. Names in non-Latin scripts depend on the PDF engine's fonts; Excel always carries them exactly.

**Notes:** the report only shows what the user may read: estimations through role and user permissions, Opportunities and Quotations through theirs (a user who can't read Quotations sees the estimation numbers and a *Generated* status, nothing else). Totals add every row's company-currency amount, so filter by Company when you run several currencies (the page warns when rows span more than one). Up to 10,000 rows are returned per query.

**Demo data:** `bench --site <staging-site> execute armoplast.setup.demo.make_report_demo_data` creates 22 backdated opportunities across every status (idempotent, fictional).

## Install / upgrade

```bash
# from the bench directory
bench get-app <repo-url-or-path> armoplast          # or copy apps/armoplast
bench --site <site> install-app armoplast           # roles, custom fields, settings defaults
bench --site <site> migrate                         # after every upgrade (idempotent after_migrate)
bench build --app armoplast && bench --site <site> clear-cache

# staging only – fictional AED demo masters (items, prices, workstations, operations, customer, lead, 2 opportunities)
bench --site <staging-site> execute armoplast.setup.demo.make_demo_data

# tests (site needs "allow_tests": true)
bench --site <staging-site> run-tests --module armoplast.tests.test_estimation
```

Then configure **Armoplast Estimation Settings**:
- Rate source and fallback.
- Estimation price list.
- Allowed Item Groups.
- Item code series (default `ARM-FG-.YYYY.-.#####`).
- BOM submission policy.
- Margin warning, overhead and rounding.
- Default FG warehouse and quotation defaults.

Give estimators the **Armoplast Estimator Profile** role profile. It contains Armoplast Estimator, Sales User, Item Manager, Manufacturing User and Stock User, which are the standard roles needed to create Items, BOMs and Quotations.

## Roles & permissions

| Role | Can |
|---|---|
| Armoplast Estimator | Create, edit and save estimations. Generating also needs standard create rights on Item, BOM and Quotation, which the profile provides. |
| Armoplast Estimation Manager | Everything above, plus manual rate overrides, item-name overrides, settings and the audit log. |
| Sales Manager / System Manager | Manage estimations. |

- Every endpoint checks DocType and document permissions. The Opportunity is checked with `check_permission("read")`.
- Generation uses the user's own Item/BOM/Quotation permissions. It never uses `ignore_permissions`.
- A BOM is submitted only if the settings allow it **and** the user has BOM submit permission. Otherwise it stays Draft and a warning is shown.
- The only `ignore_permissions` use is the audit-log writer, because users cannot create log rows themselves.

## Data model

| DocType | Purpose |
|---|---|
| **Armoplast Estimation** (`ARM-EST-.YYYY.-`) | Header: Opportunity snapshot, company, currency, price list, status (Draft/Ready/Generated/Revised), revision, totals, generated Quotation, idempotency key, generation summary |
| Armoplast Estimate Product (child) | One row per quote line. Holds a stable `line_id`, scope and spec, quantities and UOMs, pricing mode, cost snapshot, status, fingerprint, the generated Item/BOM and the previous revision's Item/BOM. |
| Armoplast Estimate Material (child) | Raw materials keyed by `line_id`: qty plus a Per Unit / Per Batch basis, UOM and conversion, rate with source and as-of date, manual flag, waste % |
| Armoplast Estimate Operation (child) | Operations keyed by `line_id`: workstation, time in minutes or hours on a Per Unit or Per Batch basis, hourly rate, manual flag. Sequence follows row order. |
| Armoplast Estimation Settings (single) | Configuration |
| Armoplast Estimation Log | Audit trail: rate/name overrides, generation, failures, revisions, BOM submitted or left Draft |

Frappe doesn't support nested child tables, so materials and operations are sibling child tables on the estimation, linked to their product row by `line_id`. The server rejects rows that reference an unknown line.

### Custom fields on standard doctypes (created by `after_install`/`after_migrate`)

| DocType | Field | Use |
|---|---|---|
| Item | `armo_source_opportunity`, `armo_source_estimation`, `armo_line_id`, `armo_scope_fingerprint`, `armo_specification` (tab *Armoplast*) | Traceability |
| BOM | `armo_source_estimation`, `armo_line_id`, `armo_scope_fingerprint` | Traceability and reuse lookup |
| Quotation / Sales Order | `armo_source_estimation` | Maps Quotation → Sales Order |
| Quotation Item / Sales Order Item | `armo_line_id`, `armo_bom_no` | The quoted BOM per row. It maps to Sales Order Item by the same fieldname, and the standard `bom_no` is pinned to it. |

## Site audit (ERPNext 15.104 / Frappe 15.104) and how it shaped the design

| Finding | Decision |
|---|---|
| `Quotation Item` has **no** `bom_no`; `Sales Order Item.bom_no` exists, and Production Plan uses it | Added `armo_bom_no` on both item tables. A Sales Order `before_validate` hook pins `bom_no` to it. |
| `get_work_order_items` (the Sales Order → Work Order dialog) uses `get_default_bom(item)` and ignores the row BOM | Overridden via `override_whitelisted_methods` to prefill the quoted BOM. A Work Order `validate` hook **blocks** a different BOM for an estimated SO line. |
| BOM `rm_cost_as_per` has no "Manual" option; BOM keeps explicit non-zero item rates | BOM rows carry the estimated rate, and `rm_cost_as_per` follows the configured source. Zero or missing rates block generation, so BOM never silently re-prices them. |
| BOM operation cost = `hour_rate × time_in_mins / 60` per BOM quantity | Estimate operation time is converted to **minutes per BOM batch** once. Costs scale with BOM output qty and aren't double-counted. |
| `make_quotation` (Opportunity → Quotation) only sets `opportunity` when the Opportunity has no items | Standard mapping is reused, then the Opportunity, rows (`prevdoc_*`), estimation link and rates are set explicitly. `ignore_pricing_rule = 1` keeps the estimator's price. Rate and qty are verified after insert. |
| UOMs such as Box are "must be whole number" | Validated during estimation, before ERPNext would reject the BOM |
| A Desk page slug `armoplast-estimation` collides with the *Armoplast Estimation* list route | The page lives at `/app/smart-estimation` |

## Costing (server-side, Decimal) — `armoplast/estimation/costing.py`

```
material amount (batch)  = qty × (bom_qty if Per Unit) × rate            waste = amount × waste%
operation cost (batch)   = minutes × (bom_qty if Per Unit) / 60 × hourly rate
base                     = materials + waste + operations + additional cost
overhead                 = base × overhead%   (only if enabled; shown separately)
unit cost (stock UOM)    = (base + overhead) / bom_qty
unit cost (selling UOM)  = unit cost × stock-units-per-selling-unit
Target Margin m          : rate = cost / (1 − m)   (m ≥ 100 % is an error)
Markup u                 : rate = cost × (1 + u)
margin % = (rate − cost)/rate      markup % = (rate − cost)/cost
line amount = rate × qty           line cost = cost × qty           line GP = amount − cost
```

- Rates come from **Price List**, **Valuation Rate** or **Last Purchase Rate**, with an optional fallback. Each rate shows its source and as-of date, with a stale-rate warning.
- A missing rate is flagged **Missing Cost** and blocks generation. It is never treated as zero.
- Non-manual rates are always re-read on the server, so client-side tampering is ignored. Manual rates need the override role and are audited.
- The page doesn't hold its own copy of the formulas: every edit calls `calculate_estimate`, debounced.
- The spec's walnut-box example reproduces exactly: materials AED 87, operations AED 85, 10 % overhead AED 17.20, unit cost AED 189.20, rate at 35 % margin AED 291.08.

## Production identity, reuse and revisions

- The **scope fingerprint** is a SHA-256 of Item Group, family, scope text, dimensions and specs, internal notes, drawing, stock UOM, BOM qty, materials (item, UOM, batch qty) and operations (operation, workstation, minutes). Prices and quote qty are excluded.
- Generation plans each line:
  1. **Reuse** the previous revision's Item and BOM if the fingerprint is unchanged.
  2. If the scope changed: create a **new BOM on the same Item** while that Item has no orders, Work Orders or stock (policy *Auto*). Otherwise create a **new Item**. The policy can be forced to *Always New Item* or *New BOM on Same Item*.
  3. **Reuse** an existing Item and BOM with an identical fingerprint and the same Item Group (setting).
  4. Otherwise create a **new Item + BOM**.
- Identical lines within one estimation share the masters.
- Existing BOMs are **never modified**.
- **New Revision** copies a Generated estimation into a new Draft (rev + 1) with a fresh validity date. It keeps line IDs and the previous Item/BOM, and marks the old estimation **Revised**. Existing Sales Orders and Work Orders keep their BOM.
- **Quotation on revision:** this happens when the revision is *generated*, not when it is created, so an abandoned revision never cancels a live quote. It runs in the same transaction as the Items and BOMs:

  | Previous Quotation | What Generate does |
  |---|---|
  | Draft | Updates **the same Quotation** in place with the revised lines (date and validity refreshed; rows the salesperson added by hand are kept at the end) |
  | Submitted (Open / Lost) | **Cancels it and creates the ERPNext amendment** (`SAL-QTN-…-1`, *Amended From* set; party, address, taxes and terms carried over) |
  | Already has a Sales Order | Can't be cancelled in ERPNext, so it is left as is and a **new Quotation** is created, with a warning |

  The confirm dialog shows which of these will happen. Updating needs *write* permission on the Quotation, and cancel-and-amend needs *cancel* permission.
- For revision lines, the Item Code column previews the Item that will be kept rather than a new provisional code.
- Item codes come from a naming series via `make_autoname`, which uses a row-locked `tabSeries` and is safe under concurrency (tested with 4 threads × 15). Codes shown before generation are marked *provisional*.

## Generation guarantees (`armoplast/estimation/generation.py`)

1. `SELECT … FOR UPDATE` on the estimation row. A concurrent or repeated request waits, then gets the stored result (`already_generated: true`).
2. Refreshes the Opportunity with a permission check and verifies the party and company haven't changed.
3. Recomputes every line on the server. Any line that is not *Ready* blocks generation with a per-line list of fixes.
4. Creates Items, BOMs and **one** Quotation inside a savepoint. On any error it rolls back to the savepoint, writes only the failure log, and nothing is left orphaned.
5. Stores the links on the estimation, its lines and the generated documents, plus the audit log.

## API (`armoplast.estimation.api`)

`get_opportunity_context`, `get_estimation_settings`, `get_material_defaults`, `get_operation_defaults`, `calculate_estimate` (POST), `save_estimation_draft` (POST, with optimistic-lock check), `get_estimation`, `validate_estimation` (POST), `get_generation_preview`, `generate_items_boms_quotation` (POST), `get_estimation_linked_documents`, `create_new_estimation_revision` (POST), `list_estimations`, `item_group_query`.

## Automated tests — `armoplast/tests/test_estimation.py` (51 tests, all passing)

> **Run tests on a dedicated test site, never on a demo, UAT or production site.** ERPNext's own `before_tests` hook runs `delete from tabItem Price`, which wipes every price list rate on the site.

Covers the spec's acceptance list:

| Spec item | Covered |
|---|---|
| 1 | Customer and Lead opportunities, missing contact fields, Lead quotation |
| 2 | Single and multiple products |
| 3 | Similar boxes get distinct Items/BOMs; identical scopes are reused |
| 4 | Concurrent code uniqueness; readable names |
| 5 | Draft edit, duplicate and delete create no masters |
| 6 | Cost maths and batch/operation scaling |
| 7 | Margin vs markup, invalid margin, below cost, missing rate |
| 8 | UOM conversions, whole-number UOMs, missing conversions |
| 9 | Exactly one Quotation; retries are idempotent |
| 10 | A simulated failure rolls everything back, and a later retry succeeds |
| 11 | Restricted users: no Opportunity access, no Item create, manual-rate override |
| 12 | Draft BOM policy; a submitted BOM isn't rewritten on revision; a draft Quotation is updated in place (keeping manual rows); a submitted one is cancelled and amended (`-1`); a failed amend restores the original |
| 13 | A revision after an order doesn't repoint the order |
| 14 | Quote sequence, description, image and amounts |
| 15 | The Work Order uses the quoted BOM even when another default exists; a wrong BOM is blocked |

Pipeline report: date presets across month/quarter/year edges and both week-start settings, stage logic for every status, price and margin maths, latest-revision handling, every filter (including a bound of 0), date bases, cards, sorting, the submitted-on stamp, Excel contents, PDF HTML escaping and engine fallback, and permissions.

Extra:
- Client injection of generated links, rate tampering, unknown line references, concurrent edit detection.
- Templates and past products, price hints, revision compare, the material picker query.
- Issue count, attachment cleaning and file linking, the source banner and the Opportunity dashboard.

The UI was also verified end to end in Chromium: a 45-check walkthrough covering every screen feature above, at 1440/1280/768/390px, in dark mode, with zero page errors.

**Naming-series counters:** creating the *first* number of a new prefix (e.g. the first Item of a new year) under concurrency deadlocks in MariaDB. `after_migrate` and a daily job pre-create this year's and next year's counter rows, so allocation only ever locks an existing row.

## User acceptance checklist (staging)

- [ ] Open `/app/smart-estimation`, pick an Opportunity (Customer, then Lead). Party, contact, dates, notes and attachments appear.
- [ ] Add Product. Pick an Item Group, write the scope, enter specs and qty. Add materials: rate, source and date fill automatically. Add operations: workstation and rate fill. The cost panel updates live.
- [ ] Switch pricing between Target Margin, Markup and Selling Rate. The price stays consistent, and the margin warning appears below the threshold.
- [ ] Add a material without a price. The line shows **Missing Cost** / Needs Revision and Generate is blocked with the reason.
- [ ] Save & Add Next, Duplicate, reorder ▲▼ and Remove. No Item or BOM is created (check the Item list).
- [ ] Save Estimation Draft (or Ctrl+S), reload and reopen. Everything persists.
- [ ] Generate. The confirmation shows *X new Items, Y reused, Z BOMs, 1 Draft Quotation*, then the success message with links.
- [ ] Open the Quotation: party, Opportunity, row order, descriptions, rates and the estimated BOM per row are correct.
- [ ] Submit the Quotation, make a Sales Order, then make a Work Order from it. The BOM is the quoted one.
- [ ] New Revision: change one line's materials and generate. Only that line gets a new BOM, and the earlier BOM and orders are unchanged.
- [ ] As an estimator without Item create permission, Generate is refused and nothing is created.

## Known limits / follow-ups

- **One currency:** estimates and the generated Quotation use the company currency. A different Opportunity currency shows a warning.
- **Overhead isn't in the BOM:** it is shown in the estimate only. The BOM holds materials and operations.
- **No cleanup of unused masters:** Items and BOMs are never deleted automatically. Revised estimations keep their masters. Generated-but-unused draft BOMs can be cancelled or deleted manually; no automated cleanup job ships yet.
- **Shared-stock costing:** isolating FIFO valuation per job isn't in scope. Distinct Items per scope avoid mixing stock between different designs. Linking a Project or Sales Order alone doesn't isolate valuation.
- **Product table isn't virtualised:** it is built for tens of lines per estimation. Opportunity and estimation pickers use Frappe's paginated, permission-aware link search.
