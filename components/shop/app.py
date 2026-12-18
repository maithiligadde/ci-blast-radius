"""The tea shop: the application the change gate protects.

It is a part like the other five (components.json: shop needs all of them),
so the gate tests it. Start it from the repo root with app.py.

Customers search the menu, place an order, and get a confirmation email with
the invoice line. Every step of that is one of the five parts in components/.

    python3 app.py               open http://localhost:8000
    python3 app.py --port 8001 --label canary   a second copy (the canary will need one)

Every order is logged as one JSON line in logs/orders.jsonl: what was asked for,
what was charged, how it ended and how long it took. Customer names are not
logged. python3 order_report.py reads it.
"""

import argparse
import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from components.email.email_text import email_body
from components.invoices.invoices import invoice_line
from components.pricing.pricing import total
from components.search.search import find, find_one

MENU = {"Green Tea": 50, "Masala Chai": 40, "Lemon Tea": 45, "Coffee": 60}
OUTCOMES = {200: "ok", 400: "bad_request", 404: "not_on_menu", 409: "which_one", 500: "server_error"}
LOG = {"file": "logs/orders.jsonl", "label": "live", "lock": threading.Lock()}


def log_order(ask, status, body, started):
    """Write one line per order. No customer names: the log is for the shop's health."""
    record = {
        "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "version": LOG["label"],
        "asked_for": ask.get("item", ""),
        "item": body.get("item"),
        "quantity": body.get("quantity"),
        "total": body.get("total"),
        "status": status,
        "outcome": OUTCOMES.get(status, "other"),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }
    with LOG["lock"], open(LOG["file"], "a") as log:
        log.write(json.dumps(record) + "\n")


def search(ask):
    """search + textclean: find teas, whatever capitals or spaces were typed."""
    return 200, {"items": find(ask.get("q", ""), list(MENU))}


def order(ask):
    """search + pricing + invoices + email: find it, price it, invoice it, confirm it."""
    item, choices = find_one(ask.get("item", ""), list(MENU))
    if item is None and choices:
        return 409, {"error": "Which one: " + " or ".join(choices) + "?", "choices": choices}
    if item is None:
        return 404, {"error": "That isn't on the menu."}
    try:
        quantity = int(ask.get("quantity", "1"))
    except ValueError:
        return 400, {"error": "Quantity must be a whole number."}
    if quantity < 1:
        return 400, {"error": "Order at least one."}
    name, price = ask.get("name") or "there", MENU[item]
    return 200, {
        "item": item,
        "quantity": quantity,
        "total": total(price, quantity),
        "invoice": invoice_line(item, price, quantity),
        "email": email_body(name, item, price, quantity),
    }


ROUTES = {"/search": search, "/order": order, "/health": lambda ask: (200, {"ok": True})}

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tea shop</title>
<style>
body{font:16px/1.5 system-ui,sans-serif;max-width:600px;margin:40px auto;padding:0 16px;color:#1d2433}
h1{margin:0}h2{margin:28px 0 0;font-size:20px}small{color:#5a6479}
form{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0}
input,button{font:inherit;padding:8px 12px;border:1px solid #c9cfdc;border-radius:8px}
button{background:#1d2433;color:#fff;border-color:#1d2433;cursor:pointer}
pre{background:#f3f5fb;padding:12px;border-radius:8px;white-space:pre-wrap;min-height:1.5em}
</style></head><body>
<h1>Tea shop</h1>
<p><small>The application the change gate protects.</small><br>Menu: MENU_HERE</p>
<h2>Find a tea</h2><small>Parts used: search, textclean</small>
<form id="s"><input name="q" value="  GREEN " aria-label="Search"><button>Search</button></form>
<pre id="so"></pre>
<h2>Place an order</h2><small>Parts used: search, pricing, invoices, email, textclean</small>
<form id="o"><input name="name" value="Asha" aria-label="Your name">
<input name="item" value="Green Tea" aria-label="Item">
<input name="quantity" type="number" min="1" value="3" aria-label="Quantity">
<button>Order</button></form>
<pre id="oo"></pre>
<script>
for (const [form, path, out] of [["s", "/search", "so"], ["o", "/order", "oo"]]) {
  document.getElementById(form).addEventListener("submit", async (e) => {
    e.preventDefault();
    const r = await fetch(path + "?" + new URLSearchParams(new FormData(e.target)));
    const body = await r.json();
    const when = new Date().toLocaleTimeString();
    const says = body.error ? body.error : body.email ? "Ordered: " + body.invoice : "Found: " + (body.items.join(", ") || "nothing");
    document.getElementById(out).textContent = when + "  " + says + "\\n\\n" + r.status + " " + JSON.stringify(body, null, 2);
  });
}
</script>
</body></html>
""".replace("MENU_HERE", " · ".join(f"{name} {price}" for name, price in MENU.items()))


class Shop(BaseHTTPRequestHandler):
    def do_GET(self):
        started = time.perf_counter()
        url = urlparse(self.path)
        if url.path == "/":
            return self.reply(200, PAGE.encode(), "text/html; charset=utf-8")
        route = ROUTES.get(url.path)
        if route is None:
            status, body = 404, {"error": "No such page."}
        else:
            ask = {key: values[0] for key, values in parse_qs(url.query).items()}
            try:
                status, body = route(ask)
            except Exception as error:
                # A crashing part becomes a server error: the canary counts these.
                self.log_error("%s failed: %r", url.path, error)
                status, body = 500, {"error": "Something went wrong."}
            if url.path == "/order":
                log_order(ask, status, body, started)
        self.reply(status, json.dumps(body).encode(), "application/json")

    def reply(self, status, data, kind):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--label", default="live", help="which version this copy is, for the log")
    parser.add_argument("--log", default=str(Path(__file__).resolve().parents[2] / "logs" / "orders.jsonl"), help="where to write the order log")
    args = parser.parse_args()
    port = args.port
    LOG.update(file=args.log, label=args.label)
    Path(args.log).parent.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", port), Shop)
    print(f"Tea shop open on http://localhost:{port}  (Ctrl+C to close)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
