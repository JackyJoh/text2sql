"""Makes shop.db: the shop schema (schema.sql) filled with made-up data, to try Explore on.

    python make_db.py                       makes shop.db
    python make_db.py postgresql://...      puts the same data in an empty Postgres database

It comes out the same every time. A few customers never ordered and one product never sold, so
questions about those have an answer.
"""
import random
import sqlite3
import sys
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIRST_DAY, LAST_DAY = date(2026, 1, 1), date(2026, 12, 20)
N_CUSTOMERS, N_ORDERS = 40, 300

FIRST_NAMES = ["Maya", "Liam", "Sofia", "Noah", "Emma", "Lucas", "Ava", "Mateo", "Yuki", "Olivia"]
LAST_NAMES = ["Lopez", "Walsh", "Rossi", "Kim", "Dubois", "Meyer", "Thompson", "Tanaka"]
COUNTRIES = ["United States", "United States", "United States", "Germany", "Germany", "United Kingdom",
             "Canada", "France", "Japan", "Spain"]
PRODUCTS = [   # name, category, price, stock
    ("Trail Runner Shoes", "Footwear", 89, 42), ("Hiking Boots", "Footwear", 149, 16),
    ("Wool Socks", "Apparel", 24.5, 130), ("Rain Jacket", "Apparel", 129, 27),
    ("Water Bottle", "Outdoor", 32, 18), ("Backpack 28L", "Outdoor", 119, 9),
    ("Trekking Poles", "Outdoor", 74, 35), ("Wireless Earbuds", "Electronics", 79, 64),
    ("GPS Watch", "Electronics", 249, 14), ("Yoga Mat", "Fitness", 45, 58),
    ("Resistance Bands", "Fitness", 19.5, 11), ("Camping Stove", "Outdoor", 65, 22),   # never sold
]


def make_rows() -> dict[str, list[tuple]]:
    """{table: its rows}"""
    rnd = random.Random(1)
    names = rnd.sample([f"{first} {last}" for first in FIRST_NAMES for last in LAST_NAMES], N_CUSTOMERS)
    customers = [(i, name, name.lower().replace(" ", ".") + "@example.com", rnd.choice(COUNTRIES),
                  str(date(2025, 1, 1) + timedelta(days=rnd.randrange(365))))
                 for i, name in enumerate(names, 1)]

    days = sorted(rnd.randrange((LAST_DAY - FIRST_DAY).days + 1) for _ in range(N_ORDERS))
    orders, items = [], []
    for order_id, day in enumerate(days, 1):
        placed = FIRST_DAY + timedelta(days=day)
        recent = (LAST_DAY - placed).days < 14
        status = rnd.choice(["paid", "shipped"] if recent else ["delivered"] * 9 + ["cancelled"])
        # Squaring makes some customers order far more than others. The last four never do.
        customer_id = 1 + int(rnd.random() ** 2 * (N_CUSTOMERS - 4))
        orders.append((order_id, customer_id, status, str(placed)))
        for product_id in rnd.sample(range(1, len(PRODUCTS)), rnd.choice([1, 1, 2, 3])):
            price = PRODUCTS[product_id - 1][2]
            items.append((len(items) + 1, order_id, product_id, rnd.choice([1, 1, 1, 2, 3]), price))

    return {"customers": customers, "products": [(i, *product) for i, product in enumerate(PRODUCTS, 1)],
            "orders": orders, "order_items": items}


def fill_sqlite(schema: str, tables: dict[str, list[tuple]]) -> None:
    path = HERE / "shop.db"
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as con:
        con.execute("PRAGMA foreign_keys = ON")
        con.executescript(schema)
        for table, rows in tables.items():
            con.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(rows[0]))})", rows)
        con.commit()


def fill_postgres(url: str, schema: str, tables: dict[str, list[tuple]]) -> None:
    import psycopg

    with psycopg.connect(url) as con:   # one transaction: if a table already exists, nothing changes
        con.execute(schema)
        for table, rows in tables.items():
            con.cursor().executemany(f"INSERT INTO {table} VALUES ({', '.join(['%s'] * len(rows[0]))})", rows)


def main() -> None:
    schema, tables = (HERE / "schema.sql").read_text(encoding="utf-8"), make_rows()
    if len(sys.argv) > 1:
        fill_postgres(sys.argv[1], schema, tables)
    else:
        fill_sqlite(schema, tables)
    print("made " + ", ".join(f"{len(rows)} {table}" for table, rows in tables.items()))


if __name__ == "__main__":
    main()
