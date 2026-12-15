"""Demo data (a fictional online shop) and a scripted offline run."""

from __future__ import annotations

import random
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from toolagent.llm import ScriptedClient, scripted_message, text_block, tool_use_block

PRODUCTS = [
    ("Clavier mécanique", "accessoires", 89.0),
    ("Souris sans fil", "accessoires", 35.0),
    ("Écran 27 pouces", "écrans", 279.0),
    ("Écran 32 pouces 4K", "écrans", 449.0),
    ("Casque audio", "audio", 129.0),
    ("Webcam HD", "accessoires", 59.0),
    ("Enceinte Bluetooth", "audio", 79.0),
    ("Station d'accueil USB-C", "accessoires", 149.0),
]
CITIES = ["Paris", "Lyon", "Marseille", "Bordeaux", "Lille", "Nantes"]

NOTES = """# Notes de l'équipe commerciale

- Objectif du trimestre : 50 000 € de chiffre d'affaires par mois.
- Les écrans sont la catégorie prioritaire pour la campagne de mars.
- Rappel : un client est « fidèle » à partir de 3 commandes.
"""


def create_demo(directory: str | Path, seed: int = 7) -> tuple[Path, Path]:
    """Create ``shop.db`` and a ``workspace`` folder. Returns their paths."""
    directory = Path(directory)
    workspace = directory / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "notes.md").write_text(NOTES, encoding="utf-8")

    db_path = directory / "shop.db"
    db_path.unlink(missing_ok=True)
    rng = random.Random(seed)
    # closing(): sqlite3's own context manager commits but does not close the file.
    with closing(sqlite3.connect(db_path)) as db, db:
        db.executescript(
            """
            CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT NOT NULL,
                                   category TEXT NOT NULL, price REAL NOT NULL);
            CREATE TABLE customers (id INTEGER PRIMARY KEY, city TEXT NOT NULL,
                                    signup_date TEXT NOT NULL);
            CREATE TABLE orders (id INTEGER PRIMARY KEY,
                                 customer_id INTEGER NOT NULL REFERENCES customers(id),
                                 product_id INTEGER NOT NULL REFERENCES products(id),
                                 quantity INTEGER NOT NULL, order_date TEXT NOT NULL);
            """
        )
        db.executemany("INSERT INTO products (name, category, price) VALUES (?, ?, ?)", PRODUCTS)
        start = date(2026, 1, 1)
        customers = [
            (rng.choice(CITIES), (start + timedelta(days=rng.randrange(0, 60))).isoformat())
            for _ in range(120)
        ]
        db.executemany("INSERT INTO customers (city, signup_date) VALUES (?, ?)", customers)
        orders = [
            (
                rng.randrange(1, 121),
                rng.randrange(1, len(PRODUCTS) + 1),
                rng.choice([1, 1, 1, 2, 3]),
                (start + timedelta(days=rng.randrange(0, 90))).isoformat(),
            )
            for _ in range(600)
        ]
        db.executemany(
            "INSERT INTO orders (customer_id, product_id, quantity, order_date) "
            "VALUES (?, ?, ?, ?)",
            orders,
        )
    return db_path, workspace


DEMO_TASK = "Quel est le chiffre d'affaires de mars 2026, et l'objectif mensuel est-il atteint ?"

MARCH_REVENUE_SQL = (
    "SELECT ROUND(SUM(o.quantity * p.price), 2) AS revenue FROM orders o "
    "JOIN products p ON p.id = o.product_id "
    "WHERE o.order_date BETWEEN '2026-03-01' AND '2026-03-31'"
)


def scripted_demo_client(march_revenue: str, gap_percent: str) -> ScriptedClient:
    """A scripted model that solves DEMO_TASK, to show the loop without an API key."""
    return ScriptedClient(
        [
            scripted_message(
                text_block("Je regarde d'abord les notes et la structure de la base."),
                tool_use_block("read_file", {"path": "notes.md"}, id="call_1"),
                tool_use_block("describe_database", {}, id="call_2"),
            ),
            scripted_message(
                tool_use_block("sql_query", {"query": MARCH_REVENUE_SQL}, id="call_3"),
            ),
            scripted_message(
                tool_use_block(
                    "calculator",
                    {"expression": f"round(({march_revenue} - 50000) / 50000 * 100, 1)"},
                    id="call_4",
                ),
            ),
            scripted_message(
                text_block(
                    f"Le chiffre d'affaires de mars 2026 est de {march_revenue} € "
                    "(somme quantité × prix sur les commandes de mars). L'objectif est de "
                    f"50 000 € par mois (notes.md) : l'écart est de {gap_percent} %, "
                    + (
                        "l'objectif est donc atteint."
                        if float(gap_percent) >= 0
                        else "l'objectif n'est donc pas atteint."
                    )
                )
            ),
        ]
    )
