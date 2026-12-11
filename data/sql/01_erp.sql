-- ERP vendor master (source system #1). Runs as Postgres init script.
CREATE ROLE tprm_ro LOGIN PASSWORD 'tprm_ro';
CREATE DATABASE erp;
\connect erp

CREATE TABLE vendors (
    supplier_id  TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    aliases      TEXT,               -- ';'-separated trade names
    gstin        TEXT,
    cin          TEXT,
    lei          TEXT,               -- not always captured in the ERP
    country      CHAR(2) NOT NULL,
    city         TEXT,
    category     TEXT,
    risk_tier    TEXT CHECK (risk_tier IN ('LOW', 'MEDIUM', 'HIGH')),
    access_level TEXT NOT NULL DEFAULT 'INTERNAL'
);

CREATE TABLE contracts (
    contract_id  TEXT PRIMARY KEY,
    supplier_id  TEXT NOT NULL REFERENCES vendors,
    type         TEXT CHECK (type IN ('MSA', 'DPA', 'SOW')),
    title        TEXT NOT NULL,
    signed_on    DATE NOT NULL,
    expires_on   DATE NOT NULL,
    value_inr    NUMERIC(14, 2),
    doc_id       TEXT,               -- document in the contract repository
    access_level TEXT NOT NULL DEFAULT 'CONFIDENTIAL'
);

CREATE TABLE vendor_reviews (
    supplier_id TEXT NOT NULL REFERENCES vendors,
    review_date DATE NOT NULL,
    review_type TEXT NOT NULL,
    reviewer    TEXT,
    PRIMARY KEY (supplier_id, review_date)
);

INSERT INTO vendors VALUES
('S-0412', 'Sunrise Chem Pvt Ltd', 'Sunrise Chemicals;Sunrise Chem', '27AABCS1234F1Z5', 'U24100MH2011PTC212345',
 '335800SUNRISECHEM041', 'IN', 'Mumbai', 'API intermediates', 'HIGH', 'INTERNAL'),
('S-0101', 'Medipack Solutions Pvt Ltd', 'Medipack', '27AACCM5678K1Z2', 'U25200MH2009PTC190011',
 '335800MEDIPACKSOL101', 'IN', 'Pune', 'Packaging', 'MEDIUM', 'INTERNAL'),
('S-0233', 'Zenith Logistics LLP', 'Zenith Logistics;Zenith', '27AAFFZ4321Q1Z9', NULL,
 '335800ZENITHLOGI0233', 'IN', 'Mumbai', 'Cold-chain logistics', 'MEDIUM', 'INTERNAL'),
('S-0350', 'CloudNova Data Services Pvt Ltd', 'CloudNova', '29AAGCC7788L1Z4', 'U72900KA2016PTC098765',
 '335800CLOUDNOVA00350', 'IN', 'Bengaluru', 'Cloud & data services', 'HIGH', 'INTERNAL'),
('S-0518', 'Apex Lab Instruments Ltd', 'Apex Lab;Apex Instruments', '36AACCA2468M1Z1', 'L33112TG2001PLC036912',
 '335800APEXLABINS0518', 'IN', 'Hyderabad', 'Lab equipment', 'LOW', 'INTERNAL'),
-- No LEI captured in the ERP: resolved by name + country (fuzzy).
('S-0620', 'GreenLeaf Reagents Pvt Ltd', 'GreenLeaf', '24AADCG1357N1Z6', NULL,
 NULL, 'IN', 'Ahmedabad', 'Reagents', 'LOW', 'INTERNAL'),
('S-0777', 'Orion Clinical Research Pvt Ltd', 'Orion CRO;Orion Clinical', '33AABCO9753P1Z3', 'U73100TN2012PTC085432',
 '335800ORIONCLINI0777', 'IN', 'Chennai', 'Clinical research (CRO)', 'HIGH', 'INTERNAL'),
-- No LEI and an abbreviated name: low-confidence match goes to the review queue.
('S-0805', 'Vertex Facility Svcs Pvt Ltd', 'Vertex', '06AAHCV8642R1Z8', NULL,
 NULL, 'IN', 'Gurugram', 'Facility services', 'LOW', 'INTERNAL');

INSERT INTO contracts VALUES
('C-2024-117', 'S-0412', 'MSA', 'Master Supply Agreement - Sunrise Chem', '2024-03-14', '2027-03-13', 45000000, 'contract_sunrise_msa', 'CONFIDENTIAL'),
('C-2023-044', 'S-0101', 'MSA', 'Master Supply Agreement - Medipack', '2023-07-01', '2027-06-30', 18000000, 'contract_medipack_msa', 'CONFIDENTIAL'),
('C-2022-031', 'S-0233', 'MSA', 'Logistics Services Agreement - Zenith', '2022-02-01', '2027-01-31', 26000000, 'contract_zenith_msa', 'CONFIDENTIAL'),
('C-2025-009', 'S-0350', 'DPA', 'Data Processing Agreement - CloudNova', '2025-04-01', '2028-03-31', 72000000, 'contract_cloudnova_dpa', 'CONFIDENTIAL'),
('C-2024-150', 'S-0518', 'MSA', 'Equipment Supply Agreement - Apex Lab', '2024-02-25', '2027-02-24', 9000000, 'contract_apex_msa', 'CONFIDENTIAL'),
('C-2023-090', 'S-0620', 'MSA', 'Reagent Supply Agreement - GreenLeaf', '2023-10-01', '2027-09-30', 4000000, 'contract_greenleaf_msa', 'CONFIDENTIAL'),
('C-2024-201', 'S-0777', 'DPA', 'Clinical Data Processing Agreement - Orion', '2024-08-01', '2027-07-31', 48000000, 'contract_orion_dpa', 'CONFIDENTIAL'),
('C-2025-077', 'S-0805', 'SOW', 'Facility Services SOW - Vertex', '2025-05-01', '2027-04-30', 6000000, 'contract_vertex_sow', 'CONFIDENTIAL');

INSERT INTO vendor_reviews VALUES
('S-0412', '2026-06-30', 'QUARTERLY', 'priya.analyst'),
('S-0412', '2026-09-30', 'QUARTERLY', 'priya.analyst'),
('S-0350', '2026-09-30', 'QUARTERLY', 'priya.analyst'),
('S-0777', '2026-09-30', 'QUARTERLY', 'priya.analyst'),
('S-0233', '2026-09-30', 'QUARTERLY', 'priya.analyst');

GRANT CONNECT ON DATABASE erp TO tprm_ro;
GRANT USAGE ON SCHEMA public TO tprm_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO tprm_ro;
