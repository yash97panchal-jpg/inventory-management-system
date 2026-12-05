import argparse
import csv
import io
import os
import re
import secrets
import sqlite3
from contextlib import closing
from decimal import Decimal
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from urllib.parse import parse_qsl, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.getenv("INVENTORY_DB", str(ROOT / "instance" / "inventory.sqlite3")))
PAGE = Template((ROOT / "templates" / "index.html").read_text(encoding="utf-8"))
STATIC_FILES = {
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    "/static/inventory.js": ("inventory.js", "text/javascript; charset=utf-8"),
}
STOCK_LABELS = {"": "All stock levels", "healthy": "In stock", "low": "Low stock", "out": "Out of stock"}
STOCK_FILTERS = {
    "healthy": "quantity > reorder_level",
    "low": "quantity BETWEEN 1 AND reorder_level",
    "out": "quantity = 0",
}
PRODUCT_ROUTE = re.compile(r"/products(?:/([1-9][0-9]{0,17})(?:/(movements|archive))?)?")
FORM_TOKEN = secrets.token_urlsafe(32)


def connect():
    connection = sqlite3.connect(DATABASE, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.create_function("casefold", 1, str.casefold, deterministic=True)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect()) as connection:
        connection.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))


def filters_from(query):
    status = query.get("status", "")
    return {
        "q": query.get("q", "").strip()[:100],
        "category": query.get("category", "").strip()[:60],
        "status": status if status in STOCK_LABELS else "",
    }


def inventory_rows(connection, filters):
    conditions = ["archived = 0"]
    parameters = []
    if filters["q"]:
        term = filters["q"].casefold()
        conditions.append("(instr(casefold(name), ?) > 0 OR instr(casefold(sku), ?) > 0)")
        parameters.extend([term, term])
    if filters["category"]:
        conditions.append("category = ?")
        parameters.append(filters["category"])
    if filters["status"]:
        conditions.append(STOCK_FILTERS[filters["status"]])
    where = " AND ".join(conditions)
    return connection.execute(f"""
        SELECT * FROM products WHERE {where} ORDER BY name COLLATE NOCASE, id
    """, parameters).fetchall()


def money(paise):
    return f"{Decimal(paise) / 100:.2f}"


def options(values, selected):
    return "".join(
        f'<option value="{escape(value)}"{" selected" if value == selected else ""}>{escape(label)}</option>'
        for value, label in values
    )


def product_row(item):
    path = f'/products/{item["id"]}'
    name = escape(item["name"])
    sku = escape(item["sku"])
    category = escape(item["category"])
    quantity = item["quantity"]
    reorder = item["reorder_level"]
    cost = money(item["cost_paise"])
    stock = "out" if quantity == 0 else "low" if quantity <= reorder else "healthy"
    archive = ""
    if quantity == 0:
        archive = f"""
          <form method="post" action="{path}/archive" data-archive="{name}">
            <input type="hidden" name="form_token" value="{FORM_TOKEN}">
            <button class="button small archive" type="submit">Archive</button>
          </form>"""
    return f"""
      <tr>
        <td><strong>{name}</strong><small>{sku}</small></td><td>{category}</td>
        <td><strong>{quantity:,}</strong><small>Reorder at {reorder:,}</small></td>
        <td><span class="badge {stock}">{STOCK_LABELS[stock]}</span></td>
        <td>₹{Decimal(cost):,.2f}</td>
        <td><div class="row-actions">
          <button type="button" class="button small" data-move="{path}/movements" data-name="{name}">Adjust</button>
          <button type="button" class="button small" data-edit="{path}" data-sku="{sku}"
            data-name="{name}" data-category="{category}" data-price="{cost}" data-reorder="{reorder}">Edit</button>
          {archive}
        </div></td>
      </tr>"""


def movement_row(item):
    stock = "healthy" if item["delta"] > 0 else "out"
    return f"""
      <tr><td><strong>{escape(item["name"])}</strong><small>{escape(item["sku"])}</small></td>
        <td><span class="badge {stock}">{item["delta"]:+d}</span></td>
        <td>{item["balance"]:,}</td><td>{escape(item["note"] or "—")}</td>
        <td>{escape(item["occurred_at"])}</td></tr>"""


def dashboard(connection, filters, message="", error=False):
    summary = connection.execute("""
        SELECT COUNT(*) AS items, COALESCE(SUM(quantity), 0) AS units,
               COALESCE(SUM(quantity * cost_paise), 0) AS value,
               COALESCE(SUM(quantity <= reorder_level), 0) AS reorder
        FROM products WHERE archived = 0
    """).fetchone()
    categories = [row["category"] for row in connection.execute(
        "SELECT DISTINCT category FROM products WHERE archived = 0 ORDER BY category COLLATE NOCASE"
    )]
    products = inventory_rows(connection, filters)
    history = connection.execute("""
        SELECT m.*, p.sku, p.name FROM movements m
        JOIN products p ON p.id = m.product_id ORDER BY m.id DESC LIMIT 25
    """).fetchall()
    active_filters = {key: value for key, value in filters.items() if value}
    export_url = "/inventory.csv"
    clear_filter = ""
    if active_filters:
        export_url += "?" + urlencode(active_filters)
        clear_filter = '<a class="reset" href="/#inventory">Clear</a>'
    notice = ""
    if message:
        kind, role = ("error", "alert") if error else ("success", "status")
        notice = f'<p class="notice {kind}" role="{role}">{escape(message)}</p>'
    product_rows = "".join(map(product_row, products)) or (
        '<tr><td colspan="6" class="empty">No products match. Try clearing the filters or add a product.</td></tr>'
    )
    movement_rows = "".join(map(movement_row, history)) or (
        '<tr><td colspan="5" class="empty">Stock movements appear here when you adjust a product.</td></tr>'
    )
    return PAGE.substitute(
        notice=notice, item_count=f'{summary["items"]:,}', units=f'{summary["units"]:,}',
        value=f'₹{Decimal(summary["value"]) / 100:,.2f}', reorder=summary["reorder"],
        match_label=f'{len(products)} matching {"product" if len(products) == 1 else "products"}',
        search=escape(filters["q"]), category_options=options([(name, name) for name in categories], filters["category"]),
        stock_options=options(STOCK_LABELS.items(), filters["status"]), export_url=escape(export_url),
        clear_filter=clear_filter, product_rows=product_rows, movement_rows=movement_rows,
        form_token=FORM_TOKEN, category_suggestions="".join(f'<option value="{escape(name)}">' for name in categories),
    )


def number_field(value, label, minimum=0):
    if not re.fullmatch(r"[0-9]{1,7}", value) or not minimum <= int(value) <= 1_000_000:
        raise ValueError(f"{label} must be a whole number from {minimum:,} to 1,000,000.")
    return int(value)


def write_product(connection, product_id, form):
    sku = form.get("sku", "").strip().upper()
    name = form.get("name", "").strip()
    category = form.get("category", "").strip()
    price = form.get("price", "").strip()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{1,31}", sku):
        raise ValueError("Use a 2–32 character SKU with letters, numbers, hyphens, or underscores.")
    if not 1 <= len(name) <= 100 or not 1 <= len(category) <= 60:
        raise ValueError("Enter an item name and category.")
    if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", price):
        raise ValueError("Enter a unit cost with up to two decimal places.")
    reorder = number_field(form.get("reorder", ""), "Reorder level")
    values = (sku, name, category, int(Decimal(price) * 100), reorder)
    if product_id is None:
        connection.execute("""
            INSERT INTO products (sku, name, category, cost_paise, reorder_level) VALUES (?, ?, ?, ?, ?)
        """, values)
        return "Item added."
    updated = connection.execute("""
        UPDATE products SET sku=?, name=?, category=?, cost_paise=?, reorder_level=? WHERE id=? AND archived=0
    """, (*values, product_id))
    if updated.rowcount != 1:
        raise ValueError("This item is no longer available.")
    return "Item updated."


def record_movement(connection, product_id, delta, note):
    # Check the stock limit during the update so simultaneous withdrawals cannot oversell.
    updated = connection.execute("""
        UPDATE products SET quantity = quantity + ?
        WHERE id = ? AND archived = 0 AND quantity + ? BETWEEN 0 AND 1000000
    """, (delta, product_id, delta))
    if updated.rowcount != 1:
        raise ValueError("The item is unavailable or the movement would put stock outside 0–1,000,000 units.")
    balance = connection.execute("SELECT quantity FROM products WHERE id = ?", (product_id,)).fetchone()[0]
    connection.execute("""
        INSERT INTO movements(product_id, delta, balance, note) VALUES (?, ?, ?, ?)
    """, (product_id, delta, balance, note))


def change_inventory(connection, product_id, action, form):
    if action == "archive":
        updated = connection.execute(
            "UPDATE products SET archived=1 WHERE id=? AND quantity=0 AND archived=0", (product_id,)
        )
        if updated.rowcount != 1:
            raise ValueError("Only active items with zero stock can be archived.")
        return "Item archived. Its stock history is retained."
    if action == "movements":
        amount = number_field(form.get("amount", ""), "Quantity", 1)
        direction = form.get("direction")
        note = form.get("note", "").strip()
        if direction not in {"in", "out"}:
            raise ValueError("Select stock in or stock out.")
        if len(note) > 240:
            raise ValueError("Notes must be 240 characters or fewer.")
        record_movement(connection, product_id, amount if direction == "in" else -amount, note)
        return "Stock movement recorded."
    return write_product(connection, product_id, form)


def csv_text(value):
    if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def export_inventory(connection, filters):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["SKU", "Item", "Category", "On hand", "Reorder level", "Unit cost (INR)"])
    for item in inventory_rows(connection, filters):
        writer.writerow([item["sku"], csv_text(item["name"]), csv_text(item["category"]),
                         item["quantity"], item["reorder_level"], money(item["cost_paise"])])
    return output.getvalue().encode("utf-8-sig")


def seed_demo():
    samples = [
        ("PKG-104", "Kraft shipping box", "Packaging", 4280, 20, 156),
        ("PKG-209", "Thermal label roll", "Packaging", 23500, 12, 8),
        ("CAB-016", "USB-C braided cable", "Accessories", 34900, 15, 58),
        ("OPS-301", "Barcode scanner", "Equipment", 415000, 3, 6),
        ("OPS-115", "Packing tape dispenser", "Equipment", 46000, 6, 0),
    ]
    count = 0
    with closing(connect()) as connection, connection:
        for sku, name, category, price, level, stock in samples:
            inserted = connection.execute("""
                INSERT INTO products(sku, name, category, cost_paise, reorder_level) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(sku) DO NOTHING
            """, (sku, name, category, price, level))
            if inserted.rowcount:
                count += 1
                if stock:
                    record_movement(connection, inserted.lastrowid, stock, "Demo opening stock")
    print(f"Added {count} demo items.")


class InventoryHandler(BaseHTTPRequestHandler):
    timeout = 15

    def authorized_host(self):
        port = self.server.server_port
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed.update({"127.0.0.1", "localhost"})
        if self.headers.get("Host", "").lower() in allowed:
            return True
        self.send_error(403, "Open Stockroom on localhost.")
        return False

    def reply(self, status, body=b"", content_type="text/html; charset=utf-8", **headers):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        ))
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        if not self.authorized_host():
            return
        try:
            url = urlsplit(self.path)
            query = dict(parse_qsl(url.query, keep_blank_values=True, max_num_fields=30))
        except ValueError:
            self.send_error(400)
            return
        if url.path in STATIC_FILES:
            filename, content_type = STATIC_FILES[url.path]
            self.reply(200, (ROOT / "static" / filename).read_bytes(), content_type)
            return
        if url.path not in {"/", "/inventory.csv"}:
            self.send_error(404)
            return
        filters = filters_from(query)
        with closing(connect()) as connection:
            if url.path == "/inventory.csv":
                self.reply(200, export_inventory(connection, filters), "text/csv; charset=utf-8",
                           Content_Disposition='attachment; filename="inventory.csv"')
            else:
                self.reply(200, dashboard(connection, filters, query.get("message", "")[:240], query.get("error") == "1"))

    do_HEAD = do_GET

    def do_POST(self):
        if not self.authorized_host():
            return
        route = PRODUCT_ROUTE.fullmatch(self.path)
        if not route:
            self.send_error(404)
            return
        origin = self.headers.get("Origin")
        if origin and origin != f'http://{self.headers["Host"]}':
            self.send_error(403)
            return
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            self.send_error(415)
            return
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,5}", length) or int(length) > 16_384:
            self.send_error(413)
            return
        try:
            fields = dict(parse_qsl(self.rfile.read(int(length)).decode("utf-8"),
                                    keep_blank_values=True, max_num_fields=20, errors="strict"))
        except ValueError:
            self.send_error(400)
            return
        if not secrets.compare_digest(FORM_TOKEN.encode(), fields.get("form_token", "").encode()):
            self.send_error(403, "Reload the dashboard and submit the form again.")
            return
        item, action = route.groups()
        error = True
        try:
            with closing(connect()) as connection, connection:
                message = change_inventory(connection, int(item) if item else None, action, fields)
            error = False
        except ValueError as exc:
            message = str(exc)
        except sqlite3.IntegrityError:
            message = "This SKU already exists, including archived items."
        except sqlite3.OperationalError:
            message = "The database is temporarily unavailable. Please try again."
        self.reply(303, Location="/?" + urlencode({"message": message, "error": int(error)}) + "#inventory")


def main():
    parser = argparse.ArgumentParser(description="Run the local Stockroom dashboard.")
    parser.add_argument("--port", type=int, default=5000, help="Local port, default 5000")
    parser.add_argument("command", choices=("serve", "seed-demo"), nargs="?", default="serve")
    args = parser.parse_args()
    init_db()
    if args.command == "seed-demo":
        seed_demo()
        return
    try:
        with ThreadingHTTPServer(("127.0.0.1", args.port), InventoryHandler) as server:
            print(f"Stockroom is running at http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
