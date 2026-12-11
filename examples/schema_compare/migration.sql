BEGIN IMMEDIATE;

CREATE TABLE customers_new (
    id INTEGER PRIMARY KEY,
    active INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(80) NOT NULL,
    email TEXT
);
INSERT INTO customers_new (id, active, name)
SELECT id, active, name FROM customers;
DROP TABLE customers;
ALTER TABLE customers_new RENAME TO customers;
CREATE UNIQUE INDEX idx_customers_email ON customers(email);

CREATE TABLE invoices (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    amount_cents INTEGER NOT NULL,
    issued_at TEXT NOT NULL
);
DROP TABLE retired_notes;

COMMIT;
