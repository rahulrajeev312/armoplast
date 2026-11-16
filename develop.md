# MASTER DEVELOPMENT PROMPT — ARMOPLAST SMART ESTIMATION, ITEM, BOM & QUOTATION CREATOR

You are a senior ERPNext / Frappe framework architect, manufacturing-domain analyst, UI/UX designer, and full-stack developer. Design and implement a production-ready feature inside Armoplast's existing ERPNext instance. Your deliverable is working code in a maintainable custom Frappe app, not only mockups, pseudo-code or a technical narrative.

## 0. Mandatory first step — inspect the actual environment

- Identify the ERPNext and Frappe versions, custom apps, existing Company, currency, warehouses, item groups, item UOM rules, BOM settings, manufacturing cost setup, permissions and current Opportunity → Quotation process.
- Inspect source code and metadata for standard DocTypes: Opportunity, Item, BOM, BOM Item, BOM Operation, Quotation, Quotation Item, Sales Order Item and Work Order, as installed on this exact site/version.
- Reuse existing functionality and field names. Do not assume a field exists simply because a mockup shows it. List discovered differences before coding.
- Implement in a new or existing Armoplast-owned custom app with version-controlled code, DocTypes, patches and fixtures. Do not edit ERPNext or Frappe core files.
- Develop and test on a staging site first. Do not deploy or change live records without authorization.

## 1. Business problem and objective

Today Armoplast prepares Opportunities, BOM/estimations and Quotations, frequently reusing a generic Item Code for different bespoke designs. This is convenient during pricing but unsafe for a complete manufacturing workflow: different scopes may need different materials and operation times, and shared finished-goods Item Codes can make the BOM selected for a Work Order and stock-cost traceability incorrect.

Create one user-friendly ERPNext Desk screen where an estimator can:
1. Search for and select an existing Opportunity.
2. View auto-fetched opportunity, customer/lead and contact details.
3. Add one or multiple custom manufactured product lines.
4. Open a product editor modal for each line to define product identity, Item Group, exact scope, image/drawing, finished quantity, raw materials, operations and costing.
5. Preview estimated unit cost, total cost, planned gross profit, markup and desired selling rate.
6. Save and reopen incomplete estimations WITHOUT creating unnecessary actual Item masters or BOMs.
7. Click a single final action, **Generate Items, BOMs & Draft Quotation**, to create or reuse the correctly matched ERPNext Item and BOM for every line and produce one draft Quotation linked to the selected Opportunity.
8. Open the generated Quotation or any line's Item/BOM from the same screen.

The final interaction should take far fewer steps than manually creating Items, BOMs and Quotation lines one by one. The interface should be responsive and optimized for desktop sales-estimation teams, not look like a generic long ERPNext form.

## 2. Example user journey

A salesperson selects Opportunity `OPP-2026-0142`, whose customer wants:
- Product 1: 100 engraved wooden gift boxes with walnut finish.
- Product 2: 50 wooden gift boxes with metal handles and more complex engraving.

These products may belong to the same high-level product family but MUST retain their own production identities when their specifications and costs differ. The estimator opens Product 1, selects Finished Goods, enters dimensions and specifications, materials and operations; costing and suggested selling price update instantly. They repeat this for Product 2, review both rows, save a draft and later click Generate.

Expected result: two uniquely identified or correctly reused finished-goods Items; two BOMs reflecting distinct materials, quantities and processes; one draft Quotation linked to the Opportunity with two accurate item lines and their individual selling prices. Each line can later be traced to its precise BOM and related manufacturing documents.

## 3. Screen design — one primary page

Create a Frappe Desk Page named `Smart Estimation` at a stable route such as `/app/armoplast-estimation`. Use a modern black-and-white ERP UI: a clear hierarchy, fast searchable links, compact tables, clear status chips, inline cost totals, lightweight modals, strong primary action, and accessible keyboard/validation behavior. Use native Frappe controls where possible, or Vue inside a Desk Page if needed. Respect ERPNext authentication and permissions.

### A. Header / opportunity context

Fields or controls:
- Opportunity (required searchable Link field).
- Company (fetched or chosen from permitted options).
- Opportunity From (Customer or Lead, read-only source field).
- Party / Customer or Lead (read-only).
- Customer/Lead name.
- Contact Person, Mobile, Email (when available).
- Sales Person / assigned sales team (when available).
- Opportunity date and expected closing/delivery dates if actually available; otherwise label the dates clearly and allow a separate desired delivery date.
- Customer enquiry notes and existing opportunity attachments/drawings (authorized links only).
- Currency and quotation selling price list/default terms where needed.
- Button: Refresh Opportunity Details.

Selecting an opportunity should fetch details through one permission-checked server call. Do not create duplicate Opportunities or silently overwrite source data. On opportunity change, warn if the current estimate has unsaved products. Provide an `Open Opportunity` link.

### B. Main product table (multi-line)

Columns:
- Row / sequence.
- Product / scope summary and thumbnail.
- Automatically proposed Item Code (preview only until generated).
- Automatically proposed Item Name.
- Item Group.
- Quotation Qty and UOM.
- Estimated Unit Cost (AED, or company currency).
- Selling Rate per unit.
- Estimated Unit GP and GP %.
- Estimated Line Amount.
- Line Status (Incomplete, Ready, Generated, Needs Revision).
- Actions: Edit, Duplicate, Remove, Open Item, Open BOM.

Support multiple product lines; preserve manual ordering for the final Quotation. Top toolbar actions: `Add Product`, `Save Estimation Draft`, `Validate`, and one prominent `Generate Items, BOMs & Draft Quotation`. Show a bottom summary: count of products, aggregate estimated cost, total Quotation value and estimated gross profit. These are **estimates**, not realized manufacturing cost or actual delivered COGS.

### C. Product modal or side panel

Sections:

**1) Basic product details**
- Product Type / Category or Item Group (Link to permitted Item Group).
- Base Product Name / Product Family (optional for naming).
- Product Description / Customer-visible scope (required, rich text with safe sanitization).
- Technical specification / dimensions (optional configurable fields: length, width, height, material, finish, engraving / printing, color).
- Internal manufacturing instructions (kept out of customer quotation unless explicitly allowed).
- Reference image / drawing attachment.
- Quotation quantity (>0) and selling UOM.
- Stock UOM; validate conversion to quotation UOM.
- Warehouse or product setting only if required for downstream process.
- Automatically generated unique Item Code (read-only final value, with clearly marked preview before save).
- Automatically generated Item Name from normalized product type + important variant attributes, with length rules and a readable preview. Allow a privileged, audited display-name override if approved, while Item Code remains system-controlled.

**2) Raw materials grid**
Columns: Raw Material Item (Link), Material Description, Required Qty per BOM batch, Stock UOM, Rate (AED), Amount, Waste % or Allowance, Notes, Remove. User must be able to add rows using a searchable material master. Fetch Item description, stock UOM, and a configured estimation-rate source automatically; show source and timestamp. If no valid rate is found, flag Missing Cost and require permitted manual entry or a documented fallback. Support UOM conversions and separate per-unit versus per-batch quantities.

**3) Operations grid**
Columns: Sequence, Operation (Link), Workstation (Link), Planned Time (minutes or hours, shown clearly), Workstation Hourly Rate, Estimated Operation Cost, Notes, Remove. Fetch default Workstation and rate where configured; permit role-controlled overrides. Support CNC cutting, engraving, finishing, assembly and other operations already configured in ERPNext. Operation costs must scale correctly with BOM output quantity and not be double-counted.

**4) Estimation & pricing**
Compute on the server using Decimal/currency precision and show the same totals live in the UI:
- Total raw-material estimated cost for the BOM batch.
- Total planned operations cost for the BOM batch.
- Material wastage / consumable allowance, if enabled.
- Additional estimated cost / overhead, only if configured; show how it is calculated.
- Total BOM batch estimated cost.
- Estimated **unit** cost = total batch cost / BOM output quantity.
- Planned selling rate and quotation quantity.
- Estimated margin % = (selling rate − unit cost) / selling rate × 100 (where rate > 0).
- Markup % = (selling rate − unit cost) / unit cost × 100 (where cost > 0).
- If entering a target margin m: suggested selling rate = unit cost / (1 − m), with safeguards against m ≥ 1.
- If entering a markup u: suggested selling rate = unit cost × (1 + u).
- Quote line amount = selling rate × quote quantity.
- Estimated line cost = estimated unit cost × quote quantity.
- Estimated line GP = line amount − estimated line cost.
- User can enter target margin, markup or selling rate; avoid circular recalculation. Show the selected pricing mode and keep it explicit.

All costs and quote rates must display clear currency, UOM, quantity basis and correct rounding. Include a setting that determines whether estimated rates are read from an approved valuation/last purchase/custom estimation price source. Never mistake missing cost for zero cost. The user should not be misled into believing estimated cost is final production cost.

Modal buttons: `Cancel`, `Save Product to Estimation`, and optional `Save & Add Next`. Saving product to the draft is NOT the same as creating an ERPNext Item.

## 4. Data model / DocTypes

Recommended approach:

**Parent DocType: Armoplast Estimation** (standard, with its own naming series)
Fields: Opportunity, Company, Party Type, Party, Currency, Price List, Status, Revision, Quote Validity/Desired Delivery Date if relevant, Total Estimated Cost, Total Quotation Amount, Total Estimated GP, Generated Quotation Link, Generated By/At, and creation idempotency key. Include child tables or reference links as below.

**Product line data** must support multiple raw materials and operations for each product. Do NOT attempt unsupported nested child tables in Frappe. Choose one of these clean structures after site inspection:
- Preferred: an `Armoplast Estimate Product` *standard* DocType with its own `Armoplast Estimate Material` and `Armoplast Estimate Operation` child tables. The parent `Armoplast Estimation` has line rows referencing the product records and preserving quote row sequence; OR
- A parent estimation with separate Materials and Operations child tables that each hold a stable `estimate_line_id` pointing to their product-line child record. Ensure server validation of all associations.

Recommended supporting fields:
- Product line: stable UUID/line ID, technical scope JSON or explicit fields, unique scope fingerprint, sequence, production item, BOM reference, selected Item Group, BOM output quantity, quote quantity, cost and pricing snapshots, line state, source estimate revision.
- Materials: link to master Item, raw item quantity, UOM, rate, costing source, waste %, calculated amount.
- Operations: Operation, Workstation, time, hourly rate, calculated cost and sequence.
- Server-side generated links are read-only to ordinary estimators.

Add narrowly scoped Custom Fields (shipped as app fixtures or patches) to existing standard documents only where required:
- Item: source Opportunity, source Estimation, source Estimate Product, custom description/specification/fingerprint (where helpful).
- BOM: source Estimation Product and scope fingerprint.
- Quotation / Quotation Item: source Estimation and stable source product-line ID; exact BOM reference on each quote row.
- For the future Sales Order conversion: preserve source product-line ID and exact BOM reference on the corresponding Sales Order Item so a subsequent Work Order can use the intended BOM. Implement/test mapping if included in this release; do not claim it works merely because a field exists.

Use an ordinary Frappe numbering mechanism for the estimation and for finished-goods item codes. Example: `ARM-FG-2026-00001`. A code preview may be provisional; the authoritative unique code must be allocated server-side on creation, safely under concurrent requests. Suggested Item Name: `Gift Box - Walnut - Laser Engraved`. Do not use customer-sensitive descriptions as unique IDs.

## 5. Backend service / API design

Implement typed, whitelisted **server-side** methods in the custom app; do not do multi-document creation exclusively in browser JavaScript. Suggested conceptual endpoints (adapt exact names to app structure):
- `get_opportunity_context(opportunity)`
- `get_estimation_settings()`
- `get_material_defaults(item, company, uom)`
- `get_operation_defaults(operation, workstation, company)`
- `calculate_estimate(estimation_payload)`
- `save_estimation_draft(estimation_payload)`
- `validate_estimation(estimation_id)`
- `generate_items_boms_quotation(estimation_id, idempotency_key)`
- `get_estimation_linked_documents(estimation_id)`
- `create_new_estimation_revision(estimation_id)`

Permission checks: only list Opportunities user can read; `frappe.get_doc` alone does NOT automatically enforce read access for response data, so call document permission checks; ensure rights to create Item, BOM and Quotation or use an explicit narrowly scoped service role and auditable controlled privilege flow. Never use general `ignore_permissions=True` to solve access issues. Restrict manual cost overrides and approval/submission of BOMs to authorized roles. Validate all inputs on the server, not only in JS.

Write workflows using Frappe's document APIs, not direct SQL inserts. Use POST for the final action. Let a failed request roll back naturally; do not call `frappe.db.commit()` in intermediate steps. Design the operation to be idempotent: double-click, browser retry or network failure must not create duplicate Items/BOMs/Quotations. Return the already generated records for a repeated successful request.

### Final generation algorithm

1. Lock or otherwise protect the estimation against concurrent generation; verify status, revision, user permissions and idempotency key.
2. Refresh source Opportunity context; validate that the party/Company match.
3. For EVERY product line validate Item Group, quantity, UOM, material rows, operation rows (where required), intended manufactured-output nature, cost rates, positive BOM output quantity and selling rate.
4. Recompute all costs and totals on server; never trust submitted UI totals.
5. Resolve Item identity and any existing generated Item by the stable estimate product line and scope fingerprint. If it already exists for an identical finalized revision, reuse it; never silently change a previously approved BOM or an already ordered product.
6. Create unique finished-good Item records for genuinely distinct approved scopes, using correct is_stock_item/is_sales_item/is_purchase_item settings as applicable to site's ERPNext version and manufacturing policy. Honor stock UOM and Item Group defaults.
7. Create a BOM referencing the Item that was successfully created or selected. Add raw material rows and ordered operations. Check BOM-output quantity, cost basis, item/UOM conversions and BOM validity. Save or submit BOM according to the agreed authorization workflow and version-specific validations.
8. Create ONE draft Quotation for the selected Opportunity. Populate quote_to (Lead or Customer), party, company, currency, applicable customer fields, opportunity reference/mapped fields, item codes, descriptions, images (when supported), quantities, UOMs, selling rates and source product/BOM links. Preserve the item line order. Reuse standard Opportunity → Quotation mapping behavior where possible.
9. Save exact links on the estimation, product lines and generated documents; mark the estimation Generated, include linked document navigation, and store who generated it and when.
10. Return a simple result payload listing Estimation, Quotation, Item and BOM names and warnings. Ensure the entire operation is committed only on success, rolled back on failure, and is safe under retries.

**Important BOM lifecycle detail:** ERPNext requires a manufactured Item before a BOM can reference it. A BOM may be saved as a draft if approval is pending; production-ready behavior requires valid submitted BOM according to configured workflow. Do not bypass ERPNext validation or automatically submit on behalf of unauthorized users.

## 6. Safe revision and high-volume behavior

- Armoplast reportedly handles high quotation volume. Allow product draft changes, multiple save actions, and cost review before creating live Item masters.
- The main Generate action should be explicit and should show a confirmation summary: X new Items, Y reused Items, Z BOMs, 1 Draft Quotation.
- Prevent generating the same estimation twice; support a separate formal `New Revision` action that creates the next quotation revision without overwriting an earlier approved BOM used in production.
- If a scope changes after generation, create a newly versioned production specification/BOM (or distinct item as required by costing policy), preserving history and previously used references.
- Avoid creating duplicate Item masters for unchanged scopes on quote revision; use a stable scope fingerprint and a deterministic policy governed by the production identity rules.
- Make large lists paginated or virtualized, debounce search requests, and cache only non-sensitive reference masters appropriately.
- Never delete Items/BOMs just because a Quotation is lost if they have downstream references; instead track their generated-from/source status and provide a cleanup policy for genuinely unused drafts.

## 7. Manufacturing integrity / later-stage handoff

The application must not reproduce the existing problem of one generic product being used for multiple physically different finished goods. Ensure each production-distinct Item/BOM is distinguishable by the downstream Sales Order and Work Order process. Preserve a stable item-and-BOM mapping per quotation row and, during conversion to Sales Order, per Sales Order row.

Build a later-stage hook or service for Work Order creation to select the precise BOM from the order-line mapping rather than an arbitrary default BOM. If not part of this phase, document it clearly as a dependency and include a blocking warning to prevent incorrect manufacturing setup. Test delivery and costing implications where different jobs are finished and delivered out of sequence; note that linking a Project or Sales Order alone does not isolate FIFO valuation for shared stock items.

## 8. UI interactions / error messages

- Opportunity dropdown shows only accessible Opportunities and allows search by ID and name.
- Read-only fetched party fields cannot be changed in the estimation without refreshing/changing Opportunity.
- Adding an Item opens the modal; editing the row reopens it with current unsaved inputs.
- Automatic Item Code/Name previews update when group, finish or description changes. The code becomes final only at server creation.
- Raw material selection fetches rate and UOM; workstations/operations fetch time/rate defaults.
- Show loading states; prevent double submission; warn about stale cost rates.
- When cost or margin is invalid, show a specific row-level error rather than a vague server exception.
- On success, show: `Quotation QTN-... created successfully with 2 Items and 2 BOMs` with links to open.
- On a partial or rejected generation attempt, do not show success and do not leave orphaned documents; display the failed item/field and how to correct it.
- Attachments use standard Frappe File access rules; do not expose private file URLs to unauthorized users.

## 9. Example calculations (fictional AED prices for demonstration only)

Product: Walnut gift box with handle; BOM output qty = 1 Nos; quotation qty = 100 Nos.
Materials:
- MDF Board: 0.25 Sheet × AED 120 = AED 30
- Walnut Veneer: 0.30 Sheet × AED 90 = AED 27
- Metal Handles: 2 Nos × AED 15 = AED 30
Materials subtotal = AED 87 per finished unit.
Operations:
- CNC: 15 minutes × AED 120/hour = AED 30
- Laser engraving: 20 minutes × AED 90/hour = AED 30
- Assembly: 25 minutes × AED 60/hour = AED 25
Operations subtotal = AED 85 per finished unit.
Base planned unit cost = AED 172. If optional overhead is enabled at 10% of base cost: AED 17.20; estimated unit cost = AED 189.20.
At target gross margin 35%, suggested unit selling price = AED 189.20 / (1 − 0.35) = AED 291.0769, rounded according to currency policy. Quote line value = rate × 100. Clearly label this as ESTIMATED GP. Confirm whether overhead actually applies before deploying this example rule.

## 10. Security, configuration and maintainability

- Integrate with standard Frappe authentication, role permissions, user permissions and field-level checks.
- Add `Armoplast Estimation Settings` (Single DocType) with optional defaults such as price rate source, default pricing mode, allowed Item Groups, default stock UOM/warehouses, automatic BOM submission policy, margin warning threshold, quotation default settings and item naming prefix.
- Include a server-side audit log for custom rate overrides, generation/revisions, failures and who approved BOMs.
- No hard-coded company name, private site URL, passwords, supplier prices or rates in source code.
- Use hooks, patches, fixtures and migrations so installation is reproducible on staging and production. Document bench installation/upgrade commands based on the actual environment.
- Add basic observability and actionable errors; keep custom code modular and testable. Ensure frontend does not reimplement authoritative cost formulas inconsistently.
- Avoid unrelated modules and avoid making any changes to ERPNext core.

## 11. Acceptance criteria / automated tests

Build unit and integration tests for at least:
1. Opportunity belonging to Customer; Opportunity belonging to Lead; missing optional contact fields.
2. One custom product and one Quotation; multiple products under one Opportunity.
3. Two similar gift boxes with different raw materials/operations generate distinct production identities/BOM mappings.
4. Generated Item Code is unique across concurrent requests; name is readable.
5. Product modal save/edit/duplicate/delete before Generate does not create real Items.
6. Material costs, operation minutes × hourly rate, BOM batch quantities and quote quantities calculate correctly.
7. Target margin vs markup formulas, zero costs and missing price-source behavior.
8. Correct currency/UOM conversions and invalid/missing units.
9. Exactly one Quotation generated per final request; repeated requests return existing results.
10. Simulated failure during third-party/document creation rolls back all related database writes.
11. Restricted user cannot read an unauthorized Opportunity or generate records without correct privilege.
12. BOM draft vs submitted behavior obeys workflow and permissions; a submitted BOM is not silently rewritten.
13. When a Quotation is revised, an existing production order is not silently pointed at a new BOM.
14. Quote item sequence, descriptions, image references and amounts match saved estimation lines.
15. Work Order created downstream uses the intended item/BOM and does not silently pick unrelated default BOM.
16. Responsive, keyboard-friendly UI and meaningful validation on desktop screen sizes.

## 12. Deliverables and working method

Do not stop after high-level architectural advice. Deliver in phases:
- Phase 1: Existing ERPNext/site audit, a field mapping table, and brief implementation decisions that require approval.
- Phase 2: Custom app architecture, DocType and child table schemas, role/permission model and wireframe.
- Phase 3: Actual Frappe Page frontend and working modal, cost calculation and draft persistence.
- Phase 4: Backend API and transactional, idempotent Item/BOM/Quotation generation.
- Phase 5: Opportunity/Quotation/Item/BOM link fields, revisions, permissions and tests.
- Phase 6: Staging demo using realistic Armoplast data, user acceptance checklist, deployment guide and handover.

For every phase provide exact changed filenames, full implementation code or patches, bench commands as appropriate, and a short verification checklist. Never invent a working integration if it has not been tested. If a field or ERPNext feature is absent in the installed version, inspect and adapt the actual implementation rather than guessing.

### Final system behavior in one line
Select Opportunity → Add product(s) → Specify Item Group, Materials, Operations and Margin → Save/Review Estimation → Generate exact manufactured Items + BOMs → Create linked Draft Quotation → Preserve BOM references for the future Sales Order/Work Order lifecycle.
