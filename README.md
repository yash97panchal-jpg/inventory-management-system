# Stockroom | Inventory Management System

Stockroom is a local inventory dashboard with a Python standard-library backend, a SQLite database, and an HTML, CSS, and vanilla JavaScript frontend.

## Features

- Add and edit products with unique SKUs, categories, unit costs, and reorder levels.
- Record stock in and out with a note and a running balance. Stock changes and history are saved in the same SQL transaction.
- See inventory value in INR and identify low-stock and out-of-stock items.
- Search by name or SKU, filter by category and stock status, and export the filtered table to CSV.
- Archive zero-stock products while keeping their movement history.

## Run locally

Use Python 3.10 or newer. From the repository folder, start the dashboard:

```sh
python app.py
```

Open http://127.0.0.1:5000. To be able to try the dashboard with fictional inventory, run `python app.py seed-demo` before startup. To use a different port, run `python app.py --port 5001` and open that port.

The application creates `instance/inventory.sqlite3` automatically. Keep this file when updating an existing installation to retain products and stock history. The schema is in `schema.sql`. Unit costs are stored as integer paise and stock movement timestamps use UTC.

The server binds to localhost and is intended for use by one operator on their own computer.
