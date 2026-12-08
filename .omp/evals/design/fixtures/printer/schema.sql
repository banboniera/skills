CREATE TABLE sales (id INTEGER PRIMARY KEY);
CREATE TABLE fiscal_receipt_jobs (
    sale_id INTEGER PRIMARY KEY REFERENCES sales(id),
    printed_at TIMESTAMP
);
-- The printer can be unreachable during store hours. The product policy
-- on whether staff may complete the sale before a print succeeds is not recorded here.
