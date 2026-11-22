-- prfr Operations Assistant — fictional demo dataset
--
-- All companies, people, emails and incidents are invented for prfr.
-- prfr is modelled as a wholesale apparel distributor selling to retailers.
--
-- ID scheme (fixed so tests and evaluation cases can refer to records):
--   customers      c0000000-0000-4000-8000-0000000000NN   (01-20)
--   issues         e0000000-0000-4000-8000-0000000000NN   (01-15)
--   issue_updates  f0000000-0000-4000-8000-0000000000NN   (01-19)
--   next_actions   d0000000-0000-4000-8000-0000000000NN   (01-05)
--
-- Ownership (drives sales-user access; must equal the users' login emails):
--   kate@prfr.example (Kate Wood) owns customers 01-03
--   emma@prfr.example  (Emma Brooks)   owns customers 04-06
--   customers 07-20 have no account owner
--
-- Timestamps are relative to now(), so SLA deadlines look current whenever
-- the database is first initialised.


-- ---------------------------------------------------------------------------
-- Customers
-- ---------------------------------------------------------------------------
INSERT INTO customers (id, name, industry, tier, account_owner, account_owner_email, support_owner, region, contract_status, renewal_date) VALUES
  ('c0000000-0000-4000-8000-000000000001', 'Lanternfield Outfitters',         'Department Stores',    'Enterprise', 'Kate Wood', 'kate@prfr.example', 'Jack Turner', 'AMER', 'Active',  '2027-03-31'),
  ('c0000000-0000-4000-8000-000000000002', 'Saltmarsh Weavers',               'Boutique Retail',      'Mid-market', 'Kate Wood', 'kate@prfr.example', 'Jack Turner', 'EMEA', 'Active',  '2027-01-31'),
  ('c0000000-0000-4000-8000-000000000003', 'Fern & Fable Mercantile',         'Outdoor Retail',       'Enterprise', 'Kate Wood', 'kate@prfr.example', 'Jack Turner', 'APAC', 'Active',  '2026-12-20'),
  ('c0000000-0000-4000-8000-000000000004', 'Copperline Emporium',             'Department Stores',    'Enterprise', 'Emma Brooks',   'emma@prfr.example',  'Jack Turner', 'AMER', 'Active',  '2027-02-28'),
  ('c0000000-0000-4000-8000-000000000005', 'Sunreach Clothing Company',       'Chain Retail',         'Mid-market', 'Emma Brooks',   'emma@prfr.example',  'Jack Turner', 'EMEA', 'Active',  '2026-12-31'),
  ('c0000000-0000-4000-8000-000000000006', 'Orchid Atelier',                  'Luxury Retail',        'Enterprise', 'Emma Brooks',   'emma@prfr.example',  'Jack Turner', 'APAC', 'Active',  '2027-04-30'),
  ('c0000000-0000-4000-8000-000000000007', 'Marlowe Tailoring House',         'Specialty Retail',     'Mid-market', NULL,           NULL,                 'Jack Turner', 'AMER', 'Active',  '2027-01-20'),
  ('c0000000-0000-4000-8000-000000000008', 'Kestrel Garment Traders',         'Chain Retail',         'Regional',   NULL,           NULL,                 'Jack Turner', 'EMEA', 'Active',  '2027-05-31'),
  ('c0000000-0000-4000-8000-000000000009', 'Juniper Lane Boutique',           'Boutique Retail',      'Regional',   NULL,           NULL,                 'Jack Turner', 'AMER', 'Active',  '2026-12-15'),
  ('c0000000-0000-4000-8000-000000000010', 'Tidewater Department Stores',     'Department Stores',    'Enterprise', NULL,           NULL,                 'Jack Turner', 'EMEA', 'At Risk', '2026-12-31'),
  ('c0000000-0000-4000-8000-000000000011', 'Willowmere Lifestyle',            'Lifestyle Retail',     'Regional',   NULL,           NULL,                 'Jack Turner', 'APAC', 'Active',  '2027-05-15'),
  ('c0000000-0000-4000-8000-000000000012', 'Ironbridge Workwear',             'Workwear Retail',      'Mid-market', NULL,           NULL,                 'Jack Turner', 'AMER', 'Active',  '2026-12-10'),
  ('c0000000-0000-4000-8000-000000000013', 'Hollowstone Private Label',       'Private Label Retail', 'Enterprise', NULL,           NULL,                 'Jack Turner', 'EMEA', 'Active',  '2027-06-15'),
  ('c0000000-0000-4000-8000-000000000014', 'Ridgecrest Outdoor',              'Outdoor Retail',       'Regional',   NULL,           NULL,                 'Jack Turner', 'APAC', 'Active',  '2027-01-10'),
  ('c0000000-0000-4000-8000-000000000015', 'Bramble Clothiers',               'Boutique Retail',      'Regional',   NULL,           NULL,                 'Jack Turner', 'AMER', 'Paused',  '2026-12-05'),
  ('c0000000-0000-4000-8000-000000000016', 'Riverbend Threads',               'Chain Retail',         'Mid-market', NULL,           NULL,                 'Jack Turner', 'EMEA', 'Active',  '2027-03-01'),
  ('c0000000-0000-4000-8000-000000000017', 'Keystone Buying Alliance',        'Buying Group',         'Enterprise', NULL,           NULL,                 'Jack Turner', 'AMER', 'Active',  '2027-02-15'),
  ('c0000000-0000-4000-8000-000000000018', 'Cottonwood Discount Mart',        'Discount Retail',      'Mid-market', NULL,           NULL,                 'Jack Turner', 'EMEA', 'Active',  '2026-12-18'),
  ('c0000000-0000-4000-8000-000000000019', 'Larkspur Purchasing Cooperative', 'Buying Group',         'Regional',   NULL,           NULL,                 'Jack Turner', 'APAC', 'Active',  '2027-04-12'),
  ('c0000000-0000-4000-8000-000000000020', 'Grandview Merchants Group',       'Department Stores',    'Enterprise', NULL,           NULL,                 'Jack Turner', 'AMER', 'Active',  '2027-08-31');


-- ---------------------------------------------------------------------------
-- Issues (14 Open, 1 Closed)
-- ---------------------------------------------------------------------------
INSERT INTO issues (id, customer_id, title, description, status, severity, priority, owner_team, assigned_to, sla_due_at, created_at, updated_at, closed_at) VALUES
  -- Lanternfield Outfitters (kate): exactly three open issues plus one closed
  ('e0000000-0000-4000-8000-000000000001', 'c0000000-0000-4000-8000-000000000001',
   'Seam splitting on autumn chino run',
   'Lanternfield reported seams splitting on autumn chinos already on the sales floor in 22 stores.',
   'Open', 'Critical', 'P1', 'Quality Assurance', 'qa-lead@prfr.example',
   now() + interval '2 hours', now() - interval '26 hours', now() - interval '14 hours', NULL),
  ('e0000000-0000-4000-8000-000000000002', 'c0000000-0000-4000-8000-000000000001',
   'Inbound container held at West Coast port',
   'A replenishment container of core tees is held for customs inspection and may miss the holiday floor set.',
   'Open', 'High', 'P2', 'Logistics', 'logistics@prfr.example',
   now() + interval '6 hours', now() - interval '15 hours', now() - interval '8 hours', NULL),
  ('e0000000-0000-4000-8000-000000000003', 'c0000000-0000-4000-8000-000000000001',
   'Colour split wrong on knitwear purchase order',
   'Lanternfield received too many navy units and too few oatmeal units against a knitwear purchase order.',
   'Open', 'Medium', 'P3', 'Operations', 'ops@prfr.example',
   now() + interval '30 hours', now() - interval '30 hours', now() - interval '30 hours', NULL),

  -- Saltmarsh Weavers (kate)
  ('e0000000-0000-4000-8000-000000000004', 'c0000000-0000-4000-8000-000000000002',
   'Advance ship notices missing for three pallets',
   'Saltmarsh cannot schedule receiving labour because three pallets shipped without advance ship notices.',
   'Open', 'High', 'P2', 'Logistics', 'jack@prfr.example',
   now() + interval '7 hours', now() - interval '12 hours', now() - interval '9 hours', NULL),
  ('e0000000-0000-4000-8000-000000000005', 'c0000000-0000-4000-8000-000000000002',
   'Crushed cartons in knitwear delivery',
   'Several knitwear cartons arrived crushed at one regional warehouse and some garments may be damaged.',
   'Open', 'Medium', 'P3', 'Warehouse', 'warehouse@prfr.example',
   now() + interval '44 hours', now() - interval '40 hours', now() - interval '40 hours', NULL),

  -- Fern & Fable Mercantile (kate)
  ('e0000000-0000-4000-8000-000000000006', 'c0000000-0000-4000-8000-000000000003',
   'RFID labels unreadable on trail jacket range',
   'Fern & Fable stores report repeated RFID read failures on the new trail jacket range during receiving.',
   'Open', 'High', 'P2', 'RFID Engineering', 'jack@prfr.example',
   now() + interval '5 hours', now() - interval '10 hours', now() - interval '7 hours', NULL),

  -- Copperline Emporium (emma)
  ('e0000000-0000-4000-8000-000000000007', 'c0000000-0000-4000-8000-000000000004',
   'Zipper failures on insulated parka line',
   'Copperline logged 11 customer returns for broken zippers on a premium insulated parka line.',
   'Open', 'Critical', 'P1', 'Quality Assurance', 'jack@prfr.example',
   now() + interval '1 hour', now() - interval '9 hours', now() - interval '3 hours', NULL),
  ('e0000000-0000-4000-8000-000000000008', 'c0000000-0000-4000-8000-000000000004',
   'Portal delivery dates disagree with carrier tracking',
   'Delivery dates shown in the ordering portal for school uniform orders do not match carrier tracking.',
   'Open', 'Medium', 'P3', 'Logistics', 'logistics@prfr.example',
   now() + interval '70 hours', now() - interval '20 hours', now() - interval '20 hours', NULL),

  -- Sunreach Clothing Company (emma)
  ('e0000000-0000-4000-8000-000000000009', 'c0000000-0000-4000-8000-000000000005',
   'Nine cartons short on swimwear order',
   'Sunreach reported nine cartons missing from a swimwear order after receipt reconciliation.',
   'Open', 'High', 'P2', 'Fulfillment', 'jack@prfr.example',
   now() + interval '4 hours', now() - interval '8 hours', now() - interval '5 hours', NULL),

  -- Orchid Atelier (emma)
  ('e0000000-0000-4000-8000-000000000010', 'c0000000-0000-4000-8000-000000000006',
   'Care labels missing Japanese wash symbols',
   'A silk blouse run bound for APAC stores shipped with care labels that omit the required Japanese wash symbols.',
   'Open', 'Medium', 'P3', 'Compliance', 'compliance@prfr.example',
   now() + interval '90 hours', now() - interval '36 hours', now() - interval '36 hours', NULL),

  -- Unassigned accounts
  ('e0000000-0000-4000-8000-000000000011', 'c0000000-0000-4000-8000-000000000007',
   'Lapel stitching unravelling on suit jackets',
   'Marlowe Tailoring House found lapel stitching coming loose on suit jackets during customer fittings.',
   'Open', 'High', 'P2', 'Quality Assurance', 'qa-lead@prfr.example',
   now() + interval '3 hours', now() - interval '7 hours', now() - interval '4 hours', NULL),
  ('e0000000-0000-4000-8000-000000000012', 'c0000000-0000-4000-8000-000000000008',
   'Trailer arrived without packing list',
   'Kestrel received a full trailer with no packing list, which is slowing receiving and reconciliation.',
   'Open', 'Medium', 'P3', 'Logistics', 'logistics@prfr.example',
   now() + interval '22 hours', now() - interval '18 hours', now() - interval '18 hours', NULL),
  ('e0000000-0000-4000-8000-000000000013', 'c0000000-0000-4000-8000-000000000009',
   'Dye-lot shade mismatch on reordered cardigans',
   'Reordered cardigans show a visible shade difference from the first dye lot already in store.',
   'Open', 'Low', 'P4', 'Production', 'production@prfr.example',
   now() + interval '110 hours', now() - interval '50 hours', now() - interval '50 hours', NULL),
  ('e0000000-0000-4000-8000-000000000014', 'c0000000-0000-4000-8000-000000000010',
   'Carton barcode labels smudging in cold storage',
   'Tidewater stores report carton barcode labels smudging after cold storage, so cartons cannot be scanned in.',
   'Open', 'Medium', 'P3', 'Packaging', 'packaging@prfr.example',
   now() + interval '56 hours', now() - interval '28 hours', now() - interval '28 hours', NULL),

  -- Closed issue (Lanternfield)
  ('e0000000-0000-4000-8000-000000000015', 'c0000000-0000-4000-8000-000000000001',
   'Hang-tag price misprint on winter scarves',
   'Winter scarves shipped with misprinted price hang-tags. Resolved after re-tagging.',
   'Closed', 'Low', 'P4', 'Production', 'production@prfr.example',
   NULL, now() - interval '12 days', now() - interval '6 days', now() - interval '6 days');


-- ---------------------------------------------------------------------------
-- Issue updates (oldest first per issue)
-- ---------------------------------------------------------------------------
INSERT INTO issue_updates (id, issue_id, author, author_role, update_type, content, created_at) VALUES
  -- Seam splitting (Lanternfield)
  ('f0000000-0000-4000-8000-000000000001', 'e0000000-0000-4000-8000-000000000001', 'Jack Turner', 'support_user', 'status_change',
   'Issue logged after the Lanternfield quality team flagged split seams on autumn chinos in several stores.', now() - interval '26 hours'),
  ('f0000000-0000-4000-8000-000000000002', 'e0000000-0000-4000-8000-000000000001', 'qa-lead', 'engineer', 'investigation',
   'Returned samples show a broken overlock seam on the seat panel. All samples trace back to one cutting batch.', now() - interval '22 hours'),
  ('f0000000-0000-4000-8000-000000000003', 'e0000000-0000-4000-8000-000000000001', 'Jack Turner', 'support_user', 'customer_update',
   'Lanternfield told that a containment plan is being prepared and store stock is being checked.', now() - interval '18 hours'),
  ('f0000000-0000-4000-8000-000000000004', 'e0000000-0000-4000-8000-000000000001', 'qa-lead', 'engineer', 'investigation',
   'Root cause narrowed to a sewing line that ran with worn needles for two shifts. Remaining warehouse units are on hold.', now() - interval '14 hours'),

  -- Container held at port (Lanternfield)
  ('f0000000-0000-4000-8000-000000000005', 'e0000000-0000-4000-8000-000000000002', 'Jack Turner', 'support_user', 'status_change',
   'Delay logged after Lanternfield flagged that the holiday basics replenishment missed its ETA.', now() - interval '15 hours'),
  ('f0000000-0000-4000-8000-000000000006', 'e0000000-0000-4000-8000-000000000002', 'logistics', 'operations', 'investigation',
   'Container selected for customs inspection at the port. Rail transfer to the distribution centre is on hold.', now() - interval '11 hours'),
  ('f0000000-0000-4000-8000-000000000007', 'e0000000-0000-4000-8000-000000000002', 'Jack Turner', 'support_user', 'customer_update',
   'Customer told that expedited trucking from the port is being priced to protect the floor-set date.', now() - interval '8 hours'),

  -- Missing ASNs (Saltmarsh)
  ('f0000000-0000-4000-8000-000000000008', 'e0000000-0000-4000-8000-000000000004', 'Jack Turner', 'support_user', 'status_change',
   'Saltmarsh escalated missing advance ship notices after their receiving team could not schedule labour.', now() - interval '12 hours'),
  ('f0000000-0000-4000-8000-000000000009', 'e0000000-0000-4000-8000-000000000004', 'logistics', 'operations', 'investigation',
   'The three pallets were booked by hand outside the warehouse system, so no ASN was generated. Documents are being rebuilt from pick tickets.', now() - interval '9 hours'),

  -- RFID read failures (Fern & Fable)
  ('f0000000-0000-4000-8000-000000000010', 'e0000000-0000-4000-8000-000000000006', 'Jack Turner', 'support_user', 'status_change',
   'Fern & Fable reported trail jackets failing RFID reads at store receiving.', now() - interval '10 hours'),
  ('f0000000-0000-4000-8000-000000000011', 'e0000000-0000-4000-8000-000000000006', 'rfid-team', 'engineer', 'investigation',
   'A label printer profile change encoded the wrong tag header on one style range.', now() - interval '7 hours'),

  -- Zipper failures (Copperline)
  ('f0000000-0000-4000-8000-000000000012', 'e0000000-0000-4000-8000-000000000007', 'Jack Turner', 'support_user', 'status_change',
   'Copperline raised a critical quality complaint about zipper failures on insulated parkas.', now() - interval '9 hours'),
  ('f0000000-0000-4000-8000-000000000013', 'e0000000-0000-4000-8000-000000000007', 'qa-lead', 'engineer', 'investigation',
   'Failures cluster in one zipper supplier lot received last month. Samples are being pulled from the distribution centre.', now() - interval '6 hours'),
  ('f0000000-0000-4000-8000-000000000014', 'e0000000-0000-4000-8000-000000000007', 'Jack Turner', 'support_user', 'customer_update',
   'Copperline informed that a containment decision is expected within the hour.', now() - interval '3 hours'),

  -- Carton shortfall (Sunreach)
  ('f0000000-0000-4000-8000-000000000015', 'e0000000-0000-4000-8000-000000000009', 'Jack Turner', 'support_user', 'status_change',
   'Sunreach logged a nine-carton shortfall on its swimwear order after receipt reconciliation.', now() - interval '8 hours'),
  ('f0000000-0000-4000-8000-000000000016', 'e0000000-0000-4000-8000-000000000009', 'fulfillment', 'operations', 'investigation',
   'The carrier pickup scan shows nine fewer cartons than the pick list. Dock camera footage is being reviewed.', now() - interval '5 hours'),

  -- Lapel stitching (Marlowe)
  ('f0000000-0000-4000-8000-000000000017', 'e0000000-0000-4000-8000-000000000011', 'Jack Turner', 'support_user', 'status_change',
   'Marlowe Tailoring House reported lapel stitching coming loose during customer fittings.', now() - interval '7 hours'),
  ('f0000000-0000-4000-8000-000000000018', 'e0000000-0000-4000-8000-000000000011', 'qa-lead', 'engineer', 'investigation',
   'Stitch density for one production week is below specification. Machine settings are being audited.', now() - interval '4 hours'),

  -- Closed hang-tag issue (Lanternfield)
  ('f0000000-0000-4000-8000-000000000019', 'e0000000-0000-4000-8000-000000000015', 'production', 'operations', 'resolution',
   'Re-tagging finished and every affected scarf was corrected before the final shipment left the warehouse.', now() - interval '6 days');


-- ---------------------------------------------------------------------------
-- Next actions
-- ---------------------------------------------------------------------------
INSERT INTO next_actions (id, issue_id, action_text, rationale, status, created_by, assigned_to, due_at, created_at, updated_at) VALUES
  ('d0000000-0000-4000-8000-000000000001', 'e0000000-0000-4000-8000-000000000001',
   'Pull remaining autumn chino stock from sale and approve replacement units for Lanternfield.',
   'The defect is visible to shoppers and will spread if the remaining units are not contained now.',
   'Pending', 'james@prfr.example', 'qa-lead@prfr.example', now() + interval '1 hour', now() - interval '13 hours', now() - interval '13 hours'),
  ('d0000000-0000-4000-8000-000000000002', 'e0000000-0000-4000-8000-000000000002',
   'Book expedited trucking from the port and send Lanternfield a revised delivery date.',
   'The delay threatens the holiday floor set and needs a logistics recovery plan.',
   'Pending', 'james@prfr.example', 'logistics@prfr.example', now() + interval '3 hours', now() - interval '7 hours', now() - interval '7 hours'),
  ('d0000000-0000-4000-8000-000000000003', 'e0000000-0000-4000-8000-000000000007',
   'Quarantine the suspect zipper lot and send Copperline a containment update.',
   'Copperline has a critical quality issue on premium outerwear and needs immediate containment.',
   'Pending', 'james@prfr.example', 'qa-lead@prfr.example', now() + interval '45 minutes', now() - interval '2 hours', now() - interval '2 hours'),
  ('d0000000-0000-4000-8000-000000000004', 'e0000000-0000-4000-8000-000000000009',
   'Reconcile carton counts with the carrier and confirm whether this is a short-ship or a dock loss.',
   'Sunreach cannot close receipt of the swimwear order until the carton gap is explained.',
   'Pending', 'james@prfr.example', 'fulfillment@prfr.example', now() + interval '2 hours', now() - interval '4 hours', now() - interval '4 hours'),
  ('d0000000-0000-4000-8000-000000000005', 'e0000000-0000-4000-8000-000000000011',
   'Inspect the full jacket lot and agree a repair or replacement plan with Marlowe Tailoring House.',
   'Loose lapel stitching points to a production quality gap that could reach more stores.',
   'Pending', 'james@prfr.example', 'qa-lead@prfr.example', now() + interval '4 hours', now() - interval '3 hours', now() - interval '3 hours');
