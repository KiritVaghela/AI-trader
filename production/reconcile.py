"""Require agreement across the dedicated account's daily orders, fills and net positions."""
from collections import Counter, defaultdict
from math import isfinite

TERMINAL = {"COMPLETE", "REJECTED", "CANCELLED"}


class Blocked(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Blocked(reason)


def positive(value):
    return type(value) in (int, float) and isfinite(value) and value > 0


def reconcile(groups, book, day):
    expected = {o["tag"]: o for g in groups if g["day"] == day for o in g["orders"]}
    orders = {}
    ids = set()
    for row in book["orders"]:
        tag, oid = row["tag"], row["order_id"]
        require(tag in expected and tag not in orders and oid and oid not in ids,
                "Foreign or duplicate order")
        ids.add(oid)
        orders[tag] = row
    fills = defaultdict(list)
    seen = set()
    for fill in book["trades"]:
        key = fill["order_id"], fill["trade_id"]
        require(key[0] in ids and key[1] and key not in seen, "Unexpected trade")
        seen.add(key)
        fills[key[0]].append(fill)
    net = Counter()
    updates = []
    waiting = False
    for tag, o in expected.items():
        require(tag in orders, "Unresolved submission, do not resend")
        row = orders[tag]
        oid = row["order_id"]
        require(o.get("id", oid) == oid and row["quantity"] == o["quantity"]
                and row["order_type"] == "LIMIT" and row["validity"] == "IOC"
                and row["price"] == o["price"], "Order mismatch")
        qty, value = 0, 0
        for item in [row, *fills[oid]]:
            require(all(item[k] == o[k] for k in ("tradingsymbol", "exchange", "product",
                                                    "transaction_type")), "Instrument mismatch")
        for fill in fills[oid]:
            n, p = fill["quantity"], fill["average_price"]
            require(type(n) is int and n > 0 and positive(p), "Bad fill")
            require(p <= o["price"] if o["transaction_type"] == "BUY" else p >= o["price"],
                    "Fill outside limit")
            qty += n
            value += n * p
        status = row["status"]
        require(qty == row["filled_quantity"] and o.get("filled", 0) <= qty <= o["quantity"]
                and (status != "COMPLETE" or qty == o["quantity"])
                and (status != "REJECTED" or not qty), "Fill discrepancy")
        if o["status"] in TERMINAL:
            require((o["status"], o["filled"], o["value"]) == (status, qty, value),
                    "Final fill changed")
        waiting |= status not in TERMINAL
        net[o["tradingsymbol"]] += qty if o["transaction_type"] == "BUY" else -qty
        updates.append((o, dict(id=oid, status=status, filled=qty, value=value)))
    actual = {}
    for p in book["positions"]:
        if p["quantity"] != 0:
            symbol = p["tradingsymbol"]
            require(p["exchange"] == "NFO" and p["product"] == "MIS" and symbol not in actual
                    and type(p["quantity"]) is int, "External exposure")
            actual[symbol] = p["quantity"]
    require(actual == {k:v for k,v in net.items() if v}, "Position discrepancy")
    for order, change in updates:
        order.update(change)
    return waiting
