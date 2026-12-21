"""Deterministic TPC-H-inspired e-commerce dataset generator for DuckDB."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import duckdb


@dataclass(frozen=True)
class TableSchema:
    name: str
    ddl: str
    description: str
    foreign_keys: tuple[str, ...] = ()


PUBLIC_TABLES: tuple[TableSchema, ...] = (
    TableSchema(
        name="regions",
        ddl=(
            "CREATE TABLE regions (\n"
            "    region_id INTEGER PRIMARY KEY,\n"
            "    name VARCHAR NOT NULL,\n"
            "    continent VARCHAR NOT NULL\n"
            ");"
        ),
        description="Geographic sales regions and continents.",
    ),
    TableSchema(
        name="customers",
        ddl=(
            "CREATE TABLE customers (\n"
            "    customer_id INTEGER PRIMARY KEY,\n"
            "    name VARCHAR NOT NULL,\n"
            "    email VARCHAR NOT NULL,\n"
            "    segment VARCHAR NOT NULL, -- 'Enterprise', 'Mid-Market', 'SMB', 'Consumer'\n"
            "    region_id INTEGER NOT NULL REFERENCES regions(region_id),\n"
            "    signup_date DATE NOT NULL\n"
            ");"
        ),
        description="Customer accounts, market segments, and regional assignment.",
        foreign_keys=("customers.region_id -> regions.region_id",),
    ),
    TableSchema(
        name="suppliers",
        ddl=(
            "CREATE TABLE suppliers (\n"
            "    supplier_id INTEGER PRIMARY KEY,\n"
            "    name VARCHAR NOT NULL,\n"
            "    country VARCHAR NOT NULL,\n"
            "    region_id INTEGER NOT NULL REFERENCES regions(region_id),\n"
            "    rating DOUBLE NOT NULL\n"
            ");"
        ),
        description="Product suppliers, country, region, and quality rating (1.0 to 5.0).",
        foreign_keys=("suppliers.region_id -> regions.region_id",),
    ),
    TableSchema(
        name="products",
        ddl=(
            "CREATE TABLE products (\n"
            "    product_id INTEGER PRIMARY KEY,\n"
            "    name VARCHAR NOT NULL,\n"
            "    category VARCHAR NOT NULL, -- 'Cloud', 'Hardware', 'Security', 'Analytics', 'Support'\n"
            "    unit_price DOUBLE NOT NULL,\n"
            "    cost_price DOUBLE NOT NULL,\n"
            "    supplier_id INTEGER NOT NULL REFERENCES suppliers(supplier_id)\n"
            ");"
        ),
        description="Product catalog with category, list unit price, unit cost, and supplier.",
        foreign_keys=("products.supplier_id -> suppliers.supplier_id",),
    ),
    TableSchema(
        name="orders",
        ddl=(
            "CREATE TABLE orders (\n"
            "    order_id INTEGER PRIMARY KEY,\n"
            "    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),\n"
            "    order_date DATE NOT NULL,\n"
            "    status VARCHAR NOT NULL, -- 'completed', 'pending', 'cancelled', 'refunded'\n"
            "    total_amount DOUBLE NOT NULL,\n"
            "    discount_pct DOUBLE NOT NULL\n"
            ");"
        ),
        description="Customer orders with date, fulfillment status, discount percentage, and total amount.",
        foreign_keys=("orders.customer_id -> customers.customer_id",),
    ),
    TableSchema(
        name="order_items",
        ddl=(
            "CREATE TABLE order_items (\n"
            "    item_id INTEGER PRIMARY KEY,\n"
            "    order_id INTEGER NOT NULL REFERENCES orders(order_id),\n"
            "    product_id INTEGER NOT NULL REFERENCES products(product_id),\n"
            "    quantity INTEGER NOT NULL,\n"
            "    unit_price DOUBLE NOT NULL,\n"
            "    line_total DOUBLE NOT NULL\n"
            ");"
        ),
        description="Line items per order linking orders to products, quantities, and line revenue.",
        foreign_keys=(
            "order_items.order_id -> orders.order_id",
            "order_items.product_id -> products.product_id",
        ),
    ),
)

ALLOWED_TABLES: frozenset[str] = frozenset(t.name for t in PUBLIC_TABLES)


def build_database(db_path: str | Path, overwrite: bool = False) -> Path:
    """Create a deterministic, seeded DuckDB analytics database."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if not overwrite:
            return path
        path.unlink()

    rng = random.Random(42)
    conn = duckdb.connect(str(path))
    try:
        for table in PUBLIC_TABLES:
            conn.execute(table.ddl)

        # Internal restricted table (not in ALLOWED_TABLES) to test AST table allowlist
        conn.execute(
            "CREATE TABLE internal_audit_logs ("
            "log_id INTEGER PRIMARY KEY, "
            "actor VARCHAR NOT NULL, "
            "secret_token VARCHAR NOT NULL"
            ");"
        )
        conn.execute(
            "INSERT INTO internal_audit_logs VALUES (1, 'admin', 'sk-internal-secret-999');"
        )

        # 1. Regions
        regions = [
            (1, "North America", "Americas"),
            (2, "Latin America", "Americas"),
            (3, "Western Europe", "Europe"),
            (4, "Eastern Europe", "Europe"),
            (5, "Asia Pacific", "Asia"),
            (6, "Middle East & Africa", "EMEA"),
        ]
        conn.executemany("INSERT INTO regions VALUES (?, ?, ?)", regions)

        # 2. Suppliers
        suppliers = [
            (1, "Apex Silicon", "USA", 1, 4.8),
            (2, "Nordic Cloud Systems", "Sweden", 3, 4.7),
            (3, "Pacific Micro", "Japan", 5, 4.9),
            (4, "Vanguard Security Labs", "Germany", 3, 4.6),
            (5, "Andes Hardware Co", "Brazil", 2, 4.2),
            (6, "Krakow Dataworks", "Poland", 4, 4.4),
            (7, "Sahara Fiber", "UAE", 6, 4.3),
            (8, "Maple Compute", "Canada", 1, 4.5),
        ]
        conn.executemany("INSERT INTO suppliers VALUES (?, ?, ?, ?, ?)", suppliers)

        # 3. Products
        categories = {
            "Cloud": [
                ("Compute Cluster Pro", 1200.0, 420.0),
                ("Managed Vector DB", 850.0, 260.0),
                ("Object Storage Tier", 300.0, 80.0),
                ("Edge Gateway", 450.0, 140.0),
            ],
            "Hardware": [
                ("NVMe Rack Array", 3400.0, 2100.0),
                ("AI Inference Node", 5800.0, 3900.0),
                ("Smart Switch 48P", 1100.0, 620.0),
            ],
            "Security": [
                ("ZeroTrust Shield", 950.0, 240.0),
                ("SIEM Log Vault", 1500.0, 480.0),
                ("Hardware HSM Key", 720.0, 310.0),
            ],
            "Analytics": [
                ("Lakehouse Engine", 2200.0, 650.0),
                ("BI Query Accelerator", 1350.0, 400.0),
                ("Streaming Pipeline", 980.0, 290.0),
            ],
            "Support": [
                ("24/7 SRE Retainer", 2500.0, 900.0),
                ("Migration Consulting", 1800.0, 750.0),
            ],
        }
        products = []
        pid = 1
        for cat, items in categories.items():
            for pname, uprice, cprice in items:
                sid = ((pid - 1) % len(suppliers)) + 1
                products.append((pid, pname, cat, uprice, cprice, sid))
                pid += 1
        conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?, ?)", products)

        # 4. Customers (60 customers)
        segments = ["Enterprise", "Mid-Market", "SMB", "Consumer"]
        first_names = [
            "Acme", "Nimbus", "Vertex", "Horizon", "Pulse", "Stratos", "Cobalt", "Aether",
            "Quantum", "Beacon", "Summit", "Helios", "Titan", "Cinder", "Atlas",
        ]
        suffixes = ["Corp", "Labs", "Systems", "Dynamics", "Group", "AI", "Retail", "Health"]
        customers = []
        base_signup = date(2023, 1, 1)
        for cid in range(1, 61):
            cname = f"{first_names[(cid - 1) % len(first_names)]} {suffixes[(cid // 3) % len(suffixes)]} {cid}"
            email = f"billing{cid}@example.com"
            segment = segments[rng.choices([0, 1, 2, 3], weights=[20, 30, 35, 15])[0]]
            region_id = rng.randint(1, 6)
            signup_date = base_signup + timedelta(days=rng.randint(0, 700))
            customers.append((cid, cname, email, segment, region_id, signup_date))
        conn.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?)", customers)

        # 5. Orders & Order Items (300 orders across 2024-2025)
        statuses = ["completed", "pending", "cancelled", "refunded"]
        orders = []
        order_items = []
        item_id = 1
        order_start = date(2024, 1, 1)
        for oid in range(1, 301):
            cid = rng.randint(1, 60)
            odate = order_start + timedelta(days=rng.randint(0, 720))
            status = rng.choices(statuses, weights=[72, 12, 10, 6])[0]
            discount_pct = rng.choice([0.0, 0.0, 5.0, 10.0, 15.0, 20.0])

            n_items = rng.randint(1, 4)
            chosen_products = rng.sample(products, k=n_items)
            subtotal = 0.0
            for prod in chosen_products:
                p_id, _, _, uprice, _, _ = prod
                qty = rng.randint(1, 8)
                line_total = round(qty * uprice * (1.0 - discount_pct / 100.0), 2)
                subtotal += line_total
                order_items.append((item_id, oid, p_id, qty, uprice, line_total))
                item_id += 1

            orders.append((oid, cid, odate, status, round(subtotal, 2), discount_pct))

        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?)", orders)
        conn.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?, ?, ?)", order_items)
        conn.commit()
    finally:
        conn.close()

    return path
