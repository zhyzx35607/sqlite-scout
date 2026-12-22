CREATE TABLE orders (
    tenant_id INTEGER NOT NULL,
    order_id INTEGER NOT NULL,
    customer_id INTEGER NOT NULL,
    amount INTEGER NOT NULL DEFAULT 0,
    legacy_note TEXT,
    PRIMARY KEY (tenant_id, order_id)
);
CREATE INDEX idx_orders_lookup ON orders(customer_id ASC, amount DESC);
CREATE INDEX idx_orders_legacy ON orders(legacy_note);

CREATE TABLE stable_records (
    id INTEGER PRIMARY KEY,
    label TEXT
);
CREATE INDEX idx_stable_label ON stable_records(label);

CREATE TABLE old_archive (id INTEGER PRIMARY KEY);
