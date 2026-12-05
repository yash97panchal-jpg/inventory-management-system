"""Local warehouse inventory dashboard."""
import csv
import io
import os
import re
import secrets
import sqlite3
from decimal import Decimal
from pathlib import Path

import click
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for

ROOT = Path(__file__).resolve().parent
app = Flask(__name__, instance_relative_config=True)
app.config.update(
    SECRET_KEY=os.getenv("INVENTORY_SECRET") or secrets.token_hex(32),
    DATABASE=Path(os.getenv("INVENTORY_DB", str(Path(app.instance_path) / "inventory.sqlite3"))),
    MAX_CONTENT_LENGTH=16 * 1024,
    SESSION_COOKIE_SAMESITE="Lax",
    TRUSTED_HOSTS=["127.0.0.1", "localhost", "[::1]"],
)


def db():
    if "db" not in g:
        path = Path(app.config["DATABASE"])
        path.parent.mkdir(parents=True, exist_ok=True)
        g.db = sqlite3.connect(path, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.create_function("casefold", 1, str.casefold, deterministic=True)
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def init_db():
    db().executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))


@app.teardown_appcontext
def close_db(_error):
    connection = g.pop("db", None)
    if connection:
        connection.close()


@app.before_request
def verify_form_token():
    if request.method == "POST":
        expected = session.get("form_token")
        supplied = request.form.get("form_token", "")
        if not expected or not secrets.compare_digest(expected.encode(), supplied.encode()):
            abort(403, description="Reload the dashboard and submit the form again.")


@app.after_request
def secure_response(response):
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.template_filter("money")
def money(paise):
    return f"₹{Decimal(paise) / 100:,.2f}"


def inventory_rows():
    where = ["archived = 0"]
    params = []
    query = request.args.get("q", "").strip()[:100].casefold()
    category = request.args.get("category", "").strip()[:60]
    status = request.args.get("status", "")
    if query:
        where.append("(instr(casefold(name), ?) > 0 OR instr(casefold(sku), ?) > 0)")
        params.extend([query, query])
    if category:
        where.append("category = ?")
        params.append(category)
    if status == "low":
        where.append("quantity BETWEEN 1 AND reorder_level")
    elif status == "out":
        where.append("quantity = 0")
    elif status == "healthy":
        where.append("quantity > reorder_level")
    statement = "SELECT * FROM products WHERE " + " AND ".join(where) + " ORDER BY name COLLATE NOCASE, id"
    return db().execute(statement, params).fetchall()


@app.get("/")
def index():
    connection = db()
    summaries = connection.execute("""
        SELECT COUNT(*) AS items, COALESCE(SUM(quantity), 0) AS units,
               COALESCE(SUM(quantity * cost_paise), 0) AS value,
               COALESCE(SUM(quantity <= reorder_level), 0) AS reorder
        FROM products WHERE archived = 0
    """).fetchone()
    categories = connection.execute(
        "SELECT DISTINCT category FROM products WHERE archived = 0 ORDER BY category COLLATE NOCASE"
    ).fetchall()
    movements = connection.execute("""
        SELECT m.*, p.sku, p.name FROM movements m
        JOIN products p ON p.id = m.product_id ORDER BY m.id DESC LIMIT 25
    """).fetchall()
    if "form_token" not in session:
        session["form_token"] = secrets.token_urlsafe(24)
    return render_template("index.html", rows=inventory_rows(), summary=summaries,
                           categories=categories, movements=movements, filters=request.args,
                           form_token=session["form_token"])


def number_field(value, label, minimum=0):
    if not re.fullmatch(r"[0-9]{1,7}", value) or not minimum <= int(value) <= 1_000_000:
        raise ValueError(f"{label} must be a whole number from {minimum:,} to 1,000,000.")
    return int(value)


def product_fields():
    sku = request.form.get("sku", "").strip().upper()
    name = request.form.get("name", "").strip()
    category = request.form.get("category", "").strip()
    price = request.form.get("price", "").strip()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{1,31}", sku):
        raise ValueError("Use a 2–32 character SKU with letters, numbers, hyphens, or underscores.")
    if not 1 <= len(name) <= 100 or not 1 <= len(category) <= 60:
        raise ValueError("Enter an item name and category.")
    if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", price):
        raise ValueError("Enter a unit cost with up to two decimal places.")
    reorder = number_field(request.form.get("reorder", ""), "Reorder level")
    return sku, name, category, int(Decimal(price) * 100), reorder


def result(message, category="success", anchor="inventory"):
    flash(message, category)
    return redirect(url_for("index", _anchor=anchor), code=303)


@app.post("/products")
@app.post("/products/<int:product_id>")
def write_product(product_id=None):
    try:
        values = product_fields()
        connection = db()
        with connection:
            if product_id is None:
                connection.execute("""
                    INSERT INTO products (sku, name, category, cost_paise, reorder_level)
                    VALUES (?, ?, ?, ?, ?)
                """, values)
            elif connection.execute("""
                UPDATE products SET sku=?, name=?, category=?, cost_paise=?, reorder_level=?
                WHERE id=? AND archived=0
            """, (*values, product_id)).rowcount != 1:
                abort(404)
    except ValueError as error:
        return result(str(error), "error")
    except sqlite3.IntegrityError:
        return result("This SKU already exists, including archived items.", "error")
    return result("Item added." if product_id is None else "Item updated.")


def record_movement(connection, product_id, delta, note):
    updated = connection.execute("""
        UPDATE products SET quantity = quantity + ?
        WHERE id = ? AND archived = 0 AND quantity + ? BETWEEN 0 AND 1000000
    """, (delta, product_id, delta))
    if updated.rowcount != 1:
        raise ValueError("The item is unavailable or the movement would put stock outside 0–1,000,000 units.")
    balance = connection.execute("SELECT quantity FROM products WHERE id = ?", (product_id,)).fetchone()[0]
    connection.execute("INSERT INTO movements(product_id, delta, balance, note) VALUES (?, ?, ?, ?)",
                       (product_id, delta, balance, note))


@app.post("/products/<int:product_id>/movements")
def move_stock(product_id):
    try:
        amount = number_field(request.form.get("amount", ""), "Quantity", 1)
        direction = request.form.get("direction")
        if direction not in {"in", "out"}:
            raise ValueError("Select stock in or stock out.")
        note = request.form.get("note", "").strip()
        if len(note) > 240:
            raise ValueError("Notes must be 240 characters or fewer.")
        connection = db()
        with connection:
            record_movement(connection, product_id, amount if direction == "in" else -amount, note)
    except ValueError as error:
        return result(str(error), "error")
    return result("Stock movement recorded.")


@app.post("/products/<int:product_id>/archive")
def archive_product(product_id):
    connection = db()
    with connection:
        change = connection.execute(
            "UPDATE products SET archived=1 WHERE id=? AND quantity=0 AND archived=0", (product_id,)
        )
    return result("Item archived. Its stock history is retained.") if change.rowcount else result(
        "Only active items with zero stock can be archived.", "error"
    )


def csv_text(value):
    if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@app.get("/inventory.csv")
def export_inventory():
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["SKU", "Item", "Category", "On hand", "Reorder level", "Unit cost (INR)"])
    for item in inventory_rows():
        writer.writerow([item["sku"], csv_text(item["name"]), csv_text(item["category"]), item["quantity"],
                         item["reorder_level"], f'{Decimal(item["cost_paise"]) / 100:.2f}'])
    return app.response_class("\ufeff" + output.getvalue(), mimetype="text/csv",
                              headers={"Content-Disposition": 'attachment; filename="inventory.csv"'})


@app.cli.command("seed-demo")
def seed_demo():
    """Add fictional sample inventory once."""
    init_db()
    samples = [
        ("PKG-104", "Kraft shipping box", "Packaging", 4280, 20, 156),
        ("PKG-209", "Thermal label roll", "Packaging", 23500, 12, 8),
        ("CAB-016", "USB-C braided cable", "Accessories", 34900, 15, 58),
        ("OPS-301", "Barcode scanner", "Equipment", 415000, 3, 6),
        ("OPS-115", "Packing tape dispenser", "Equipment", 46000, 6, 0),
    ]
    connection = db()
    added = 0
    with connection:
        for sku, name, category, price, level, stock in samples:
            inserted = connection.execute("""
                INSERT INTO products(sku, name, category, cost_paise, reorder_level)
                VALUES (?, ?, ?, ?, ?) ON CONFLICT(sku) DO NOTHING
            """, (sku, name, category, price, level))
            if inserted.rowcount:
                added += 1
                if stock:
                    record_movement(connection, inserted.lastrowid, stock, "Demo opening stock")
    click.echo(f"Added {added} demo items.")


with app.app_context():
    init_db()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000)
