"""Small, runnable contract example with two required effects in a single SQLite database."""
import sqlite3


class Conflict(ValueError):
    pass


def initialize(connection):
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS orders(
          id INTEGER PRIMARY KEY, owner TEXT NOT NULL, operation TEXT NOT NULL, amount INTEGER NOT NULL,
          UNIQUE(owner, operation));
        CREATE TABLE IF NOT EXISTS notifications(order_id INTEGER PRIMARY KEY REFERENCES orders(id));
    """)


def confirm(connection, owner, key, amount):
    if not all(isinstance(value, str) and value.strip() for value in (owner, key)):
        raise ValueError("owner and key must be nonempty strings")
    if type(amount) is not int or not 1 <= amount <= 1_000_000:
        raise ValueError("amount outside contract")
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT id,amount FROM orders WHERE owner=? AND operation=?", (owner, key)).fetchone()
        if row:
            if row[1] != amount:
                raise Conflict("Operation has a different amount")
            return row[0]
        ident = connection.execute("INSERT INTO orders(owner,operation,amount) VALUES(?,?,?)",
                                   (owner, key, amount)).lastrowid
        connection.execute("INSERT INTO notifications(order_id) VALUES(?)", (ident,))
        return ident
