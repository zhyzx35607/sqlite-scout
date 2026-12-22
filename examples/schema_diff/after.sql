CREATE TABLE orders (
    tenant_id INTEGER NOT NULL,
    order_id INTEGER NOT NULL,
    customer_id INTEGER,
    amount DECIMAL(10, 2) DEFAULT (0.00),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (order_id, tenant_id)
);
CREATE UNIQUE INDEX idx_orders_lookup ON orders(amount ASC, customer_id DESC);
CREATE INDEX idx_orders_created_partial
    ON orders(created_at)
    WHERE created_at IS NOT NULL;
CREATE INDEX idx_orders_amount_expression ON orders(abs(amount));

CREATE TABLE stable_records (
    id INTEGER PRIMARY KEY,
    label TEXT
);
CREATE INDEX idx_stable_label ON stable_records(label);

CREATE TABLE new_archive (id INTEGER PRIMARY KEY);
