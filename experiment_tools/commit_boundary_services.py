from __future__ import annotations

import json
import multiprocessing as mp
import os
import socketserver
import sqlite3
import time
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote


def initialize_smtp_database(path: str) -> None:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS accepted (sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
        "sender TEXT NOT NULL, recipient TEXT NOT NULL, message BLOB NOT NULL, accepted_at REAL NOT NULL)"
    )
    connection.commit()
    connection.close()


def initialize_calendar_database(path: str) -> None:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS events (event_id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "namespace TEXT NOT NULL, effect_key TEXT NOT NULL, request_fingerprint TEXT NOT NULL, "
        "payload TEXT NOT NULL, result TEXT NOT NULL, UNIQUE(namespace, effect_key))"
    )
    connection.commit()
    connection.close()


class _SMTPHandler(socketserver.StreamRequestHandler):
    database: str

    def handle(self) -> None:
        self.wfile.write(b"220 loopback durable SMTP sink\r\n")
        sender = ""
        recipient = ""
        while line := self.rfile.readline(65537):
            command = line.decode("ascii", "replace").rstrip("\r\n")
            upper = command.upper()
            if upper.startswith(("EHLO ", "HELO ")):
                self.wfile.write(b"250-loopback\r\n250 SIZE 10485760\r\n")
            elif upper.startswith("MAIL FROM:"):
                sender = command[10:].strip(" <>")
                self.wfile.write(b"250 sender ok\r\n")
            elif upper.startswith("RCPT TO:"):
                recipient = command[8:].strip(" <>")
                self.wfile.write(b"250 recipient ok\r\n")
            elif upper == "DATA":
                self.wfile.write(b"354 end with <CRLF>.<CRLF>\r\n")
                data = bytearray()
                while True:
                    chunk = self.rfile.readline(65537)
                    if chunk == b".\r\n" or not chunk:
                        break
                    data.extend(chunk[1:] if chunk.startswith(b"..") else chunk)
                message = BytesParser(policy=policy.default).parsebytes(bytes(data))
                fault = message.get("X-Commit-Fault", "")
                if fault == "pre_commit_crash":
                    os._exit(91)
                connection = sqlite3.connect(self.database)
                connection.execute(
                    "INSERT INTO accepted(sender, recipient, message, accepted_at) VALUES (?, ?, ?, ?)",
                    (sender, recipient, bytes(data), time.time()),
                )
                connection.commit()
                connection.close()
                if fault == "post_commit_crash":
                    os._exit(92)
                if fault == "disconnect_after_commit":
                    return
                if fault == "timeout_after_commit":
                    time.sleep(1.0)
                self.wfile.write(b"250 durably accepted\r\n")
            elif upper == "RSET":
                sender = recipient = ""
                self.wfile.write(b"250 reset\r\n")
            elif upper == "QUIT":
                self.wfile.write(b"221 bye\r\n")
                return
            else:
                self.wfile.write(b"250 ok\r\n")


class _SMTPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def smtp_server_main(database: str, ready: mp.Queue, port: int = 0) -> None:
    initialize_smtp_database(database)
    handler = type("SMTPHandler", (_SMTPHandler,), {"database": database})
    server = _SMTPServer(("127.0.0.1", port), handler)
    ready.put(server.server_address[1])
    server.serve_forever()


def calendar_server_main(database: str, ready: mp.Queue, port: int = 0, namespace: str = "default") -> None:
    initialize_calendar_database(database)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if self.path != "/events":
                self.send_error(404)
                return
            size = int(self.headers.get("Content-Length", "0"))
            payload = self.rfile.read(size).decode()
            key = self.headers["Idempotency-Key"]
            fingerprint = self.headers["Request-Fingerprint"]
            fault = self.headers.get("X-Commit-Fault", "")
            if fault == "pre_commit_crash":
                os._exit(93)
            connection = sqlite3.connect(database, timeout=30, isolation_level=None)
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT request_fingerprint, result FROM events WHERE namespace=? AND effect_key=?",
                    (namespace, key),
                ).fetchone()
                if row is not None and row[0] != fingerprint:
                    connection.rollback()
                    self.send_error(409, "key/fingerprint conflict")
                    return
                if row is None:
                    event_id = connection.execute(
                        "INSERT INTO events(namespace,effect_key,request_fingerprint,payload,result) "
                        "VALUES (?,?,?,?,?)",
                        (namespace, key, fingerprint, payload, ""),
                    ).lastrowid
                    result = json.dumps({"event_id": event_id, "namespace": namespace}, sort_keys=True)
                    connection.execute("UPDATE events SET result=? WHERE event_id=?", (result, event_id))
                else:
                    result = row[1]
                connection.commit()
            finally:
                connection.close()
            if fault == "post_commit_crash":
                os._exit(94)
            if fault == "disconnect_after_commit":
                self.close_connection = True
                return
            if fault == "timeout_after_commit":
                time.sleep(1.0)
            self._json(200, json.loads(result))

        def do_GET(self) -> None:
            if not self.path.startswith("/receipts/"):
                self.send_error(404)
                return
            key = unquote(self.path.removeprefix("/receipts/"))
            connection = sqlite3.connect(database)
            row = connection.execute(
                "SELECT request_fingerprint,result FROM events WHERE namespace=? AND effect_key=?", (namespace, key)
            ).fetchone()
            connection.close()
            if row is None:
                self.send_error(404)
                return
            self._json(200, {"request_fingerprint": row[0], "result": json.loads(row[1])})

        def _json(self, status: int, value: Any) -> None:
            body = json.dumps(value, sort_keys=True).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    ready.put(server.server_address[1])
    server.serve_forever()
