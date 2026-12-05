# Stockroom | Inventory Management System

A mid-level inventory project built with Python, Flask, SQLite, HTML, CSS, and vanilla JavaScript. It runs locally and stores inventory data in a SQLite file.

## Features

- Add and edit catalogue items with unique SKUs, categories, cost, and reorder levels.
- Record incoming and outgoing stock with a note and a running balance. SQL transactions keep the quantity and audit history in sync and prevent negative stock.
- View units on hand, stock valuation in INR, and products that need replenishment.
- Search by name or SKU, filter by category and stock status, and export the filtered table as CSV.
- Archive zero-stock products while keeping their movement history.
- Load fictional demo inventory with an idempotent command.

## Run locally

Requires Python 3.10 or newer. Create and activate a virtual environment if desired, then run these commands from the repository root.

```sh
python -m pip install -r requirements.txt
python -m flask --app app seed-demo
python app.py
```

Open http://127.0.0.1:5000. The demo seed is optional. If port 5000 is already in use, run `python -m flask --app app run --port 5001` and open that port.

SQLite creates `instance/inventory.sqlite3` on first start. The schema lives in `schema.sql`. The two tables hold the product catalogue and stock movements. Costs are stored as integer paise, and stock movement timestamps use UTC.

This is a single-operator, local portfolio app. The development server binds to loopback. A shared deployment would need authentication and a production server.
