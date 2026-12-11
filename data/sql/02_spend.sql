-- Spend / purchase orders (source system #2). Indian fiscal year: FY26 = Apr 2025 - Mar 2026.
CREATE DATABASE spend;
\connect spend

CREATE TABLE purchase_orders (
    po_id        TEXT PRIMARY KEY,
    supplier_id  TEXT NOT NULL,      -- ERP supplier_id
    po_date      DATE NOT NULL,
    fiscal_year  TEXT NOT NULL,
    category     TEXT NOT NULL,
    amount_inr   NUMERIC(14, 2) NOT NULL
);

-- One PO per supplier per month for FY25 and FY26, with deterministic amounts.
WITH base(supplier_id, category, monthly_inr) AS (
    VALUES ('S-0350', 'Cloud & data services', 9500000),
           ('S-0412', 'API intermediates',     8000000),
           ('S-0777', 'Clinical research',     6000000),
           ('S-0233', 'Logistics',             3500000),
           ('S-0101', 'Packaging',             2500000),
           ('S-0518', 'Lab equipment',         1200000),
           ('S-0805', 'Facility services',      800000),
           ('S-0620', 'Reagents',               500000)
), months AS (
    SELECT generate_series(DATE '2024-04-01', DATE '2026-03-01', INTERVAL '1 month')::date AS po_date
)
INSERT INTO purchase_orders
SELECT 'PO-' || to_char(m.po_date, 'YYYYMM') || '-' || b.supplier_id,
       b.supplier_id,
       m.po_date,
       CASE WHEN m.po_date >= DATE '2025-04-01' THEN 'FY26' ELSE 'FY25' END,
       b.category,
       b.monthly_inr * (1 + (extract(month FROM m.po_date)::int % 3) * 0.05)
FROM base b CROSS JOIN months m;

GRANT CONNECT ON DATABASE spend TO tprm_ro;
GRANT USAGE ON SCHEMA public TO tprm_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO tprm_ro;
