CREATE TABLE customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    legacy_code CHAR(8)
);
CREATE INDEX idx_customers_name ON customers(name);
INSERT INTO customers (id, name, active, legacy_code)
VALUES (1, '样例客户', 1, 'OLD00001');

CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    total_cents INTEGER NOT NULL
);
INSERT INTO orders (id, customer_id, total_cents) VALUES (101, 1, 2599);

CREATE TABLE retired_notes (
    id INTEGER PRIMARY KEY,
    note TEXT NOT NULL
);

