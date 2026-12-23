"""Dữ liệu của cửa hàng và mọi việc ghi vào đó.

Mô hình chỉ gọi được các công cụ ở lớp `Shop`. Công cụ nào cũng tự kiểm danh tính và luật rồi ghi
trong cùng một giao dịch, nên lời khách hay lời mô hình đều không đổi được kết quả.
"""

import json
import re
import secrets
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import rules
from .rules import HANDOFF, RECOVERY, REFUND, Order, Verdict

VN = timezone(timedelta(hours=7))
# shortcut: đếm số lần thử sai theo từng cuộc trò chuyện. Mở ra mạng thì phải đếm thêm theo mã đơn,
# vì người dò số điện thoại có thể mở cuộc trò chuyện mới.
MAX_CHECKS = 5
CUSTOMER, AGENT, STAFF, NOTICE = "customer", "agent", "staff", "notice"
HANDOFF_REASONS = ("customer_request", "payment_problem", "cannot_verify", "other")
EXCEPTION = "policy_exception"  # có tên riêng để mô hình nói thật lý do, rồi bị từ chối

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT NOT NULL UNIQUE, email TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers, product TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('card_code', 'top_up')),
    amount INTEGER NOT NULL CHECK (amount > 0), account TEXT, created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS payments (
    reference TEXT PRIMARY KEY, order_id TEXT REFERENCES orders, amount INTEGER NOT NULL,
    method TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('pending', 'settled', 'failed')),
    at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders,
    status TEXT NOT NULL CHECK (status IN ('delivered', 'failed', 'cancelled')),
    sent_to TEXT NOT NULL, at TEXT NOT NULL, redeemed_at TEXT, chat_id TEXT REFERENCES chats
) STRICT;
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY, language TEXT NOT NULL, customer_id INTEGER REFERENCES customers,
    status TEXT NOT NULL DEFAULT 'agent' CHECK (status IN ('agent', 'staff')),
    failed_checks INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats,
    role TEXT NOT NULL CHECK (role IN ('customer', 'agent', 'staff', 'notice')),
    text TEXT NOT NULL, vi TEXT, image BLOB, image_type TEXT, at TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats,
    kind TEXT NOT NULL CHECK (kind IN ('refund', 'recovery', 'handoff')),
    order_id TEXT REFERENCES orders, reason TEXT NOT NULL, amount INTEGER NOT NULL DEFAULT 0,
    account TEXT, created_at TEXT NOT NULL, actor TEXT, note TEXT, decided_at TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'approved', 'rejected'))
) STRICT;
CREATE UNIQUE INDEX IF NOT EXISTS one_request ON cases (order_id, kind, reason)
WHERE kind <> 'handoff';
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL,
    chat_id TEXT, ref TEXT NOT NULL, detail TEXT NOT NULL
) STRICT;
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'nhật ký chỉ được ghi thêm'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'nhật ký chỉ được ghi thêm'); END;
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats, at TEXT NOT NULL,
    task TEXT NOT NULL, seconds REAL NOT NULL, tokens_in INTEGER NOT NULL,
    tokens_out INTEGER NOT NULL, tools TEXT NOT NULL, error TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS orders_customer ON orders (customer_id);
CREATE INDEX IF NOT EXISTS payments_order ON payments (order_id);
CREATE INDEX IF NOT EXISTS deliveries_order ON deliveries (order_id);
CREATE INDEX IF NOT EXISTS messages_chat ON messages (chat_id);
CREATE INDEX IF NOT EXISTS events_chat ON events (chat_id);
CREATE INDEX IF NOT EXISTS calls_chat ON calls (chat_id);
"""


class Unknown(LookupError):
    """Không có cuộc trò chuyện hay việc cần duyệt với mã này."""


class Refused(ValueError):
    """Không làm. Câu tiếng Anh để mô hình giải thích cho khách, câu tiếng Việt cho nhân viên."""

    def __init__(self, english: str, vietnamese: str = ""):
        super().__init__(vietnamese or english)
        self.english = english


def phone_key(phone: str) -> str:
    """0912 345 678, +84 912 345 678 và 0084912345678 là một số."""
    digits = re.sub(r"\D", "", phone)
    if digits.startswith("00"):
        return digits[2:]
    return f"84{digits[1:]}" if digits.startswith("0") else digits


def id_key(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


class Shop:
    def __init__(
        self,
        path: Path,
        now: Callable[[], datetime] = lambda: datetime.now(VN),
        enforce: bool = True,
    ):
        # enforce=False chỉ dùng để đo: xem mô hình tự làm sai bao nhiêu khi không có code chặn.
        self.path, self.now, self.enforce = path, now, enforce
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            yield db
        finally:
            db.close()  # giao dịch còn dở thì SQLite tự hủy

    @contextmanager
    def writing(self) -> Iterator[sqlite3.Connection]:
        """Một giao dịch ghi: xong hết thì lưu, có lỗi thì không lưu gì."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")  # giữ quyền ghi ngay, người thứ hai phải chờ
            yield db
            db.execute("COMMIT")

    def stamp(self) -> str:
        return self.now().isoformat(timespec="seconds")

    def note(self, db, actor: str, event: str, chat_id: str | None, ref: str, **detail) -> None:
        row = (self.stamp(), actor, event, chat_id, ref, json.dumps(detail, ensure_ascii=False))
        db.execute(
            "INSERT INTO events (at, actor, event, chat_id, ref, detail) VALUES (?, ?, ?, ?, ?, ?)",
            row,
        )

    # Đọc đơn hàng

    def order(self, db, order_id: str) -> Order | None:
        def rows(table: str, columns: str, by: str) -> list[dict]:
            query = f"SELECT {columns} FROM {table} WHERE order_id = ? ORDER BY {by}"
            found = [dict(row) for row in db.execute(query, (order_id,))]
            for row in found:
                for key in {"at", "redeemed_at"} & {k for k, v in row.items() if v}:
                    row[key] = datetime.fromisoformat(row[key])
            return found

        head = db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if head is None:
            return None
        payments = rows("payments", "reference, amount, method, status, at", "at, reference")
        deliveries = rows("deliveries", "status, sent_to, at, redeemed_at", "id")
        requests = rows("cases", "kind, reason, amount, status, account", "id")
        return Order(
            **{**dict(head), "created_at": datetime.fromisoformat(head["created_at"])},
            payments=tuple(rules.Payment(**row) for row in payments),
            deliveries=tuple(rules.Delivery(**row) for row in deliveries),
            requests=tuple(rules.Request(**row) for row in requests if row["kind"] != HANDOFF),
        )

    def view(self, order: Order) -> dict:
        """Những gì mô hình được thấy về một đơn, kèm sẵn việc nào được làm và vì sao."""
        sent = order.delivery or next(iter(order.deliveries[-1:]), None)
        shown = {
            "order_id": order.id,
            "product": order.product,
            "type": order.kind,
            "price": order.amount,
            "ordered_at": rules.day_time(order.created_at),
            "payments": [
                {
                    "reference": p.reference,
                    "amount": p.amount,
                    "method": p.method,
                    "status": p.status,
                    "at": rules.day_time(p.at),
                }
                for p in order.payments
            ],
            "delivery": sent
            and {
                "status": sent.status,
                "at": rules.day_time(sent.at),
                "sent_to": sent.masked,
                "code_redeemed_at": sent.redeemed_at and rules.day_time(sent.redeemed_at),
            },
            "requests": [
                {"type": r.kind, "reason": r.reason, "amount": r.amount, "status": r.status}
                for r in order.requests
            ],
        }
        if order.account:
            shown["game_account"] = order.account
        if order.policy != rules.POLICIES[0]:  # đơn cũ theo chính sách cũ
            shown["policy_of_this_order"] = [*order.policy.clauses().values()]
        if self.enforce:
            shown["options"] = {
                name: f"{'yes' if verdict.ok else 'no'}: {verdict.say()}"
                for name, verdict in rules.options(order, self.now()).items()
            }
        return shown

    def facts(self, chat_id: str) -> dict:
        """Những gì cửa hàng biết ngay lúc này về người đang trò chuyện."""
        with self.connect() as db:
            chat = self.chat(db, chat_id)
            facts = {"now": f"{rules.day_time(self.now())} (Vietnam time)"}
            if chat["customer_id"] is None:
                return {**facts, "customer_verified": False}
            query = """SELECT ref FROM events WHERE chat_id = ?
                AND event IN ('verify_customer', 'open_order') GROUP BY ref ORDER BY min(seq)"""
            seen = [row["ref"] for row in db.execute(query, (chat_id,))]
            query = "SELECT id FROM orders WHERE customer_id = ? ORDER BY created_at DESC LIMIT 10"
            others = [row["id"] for row in db.execute(query, (chat["customer_id"],))]
            query = "SELECT detail FROM events WHERE chat_id = ? AND event = 'find_payment'"
            receipts = [json.loads(row["detail"])["told"] for row in db.execute(query, (chat_id,))]
            return {
                **facts,
                "customer_verified": True,
                "orders": [self.view(self.order(db, ref)) for ref in seen],
                "other_orders_of_this_customer": [ref for ref in others if ref not in seen],
                "payments_checked": receipts,
            }

    # Cuộc trò chuyện

    def start(self, language: str) -> str:
        chat_id = secrets.token_urlsafe(18)
        with self.writing() as db:
            row = (chat_id, language, self.stamp())
            db.execute("INSERT INTO chats (id, language, created_at) VALUES (?, ?, ?)", row)
        return chat_id

    def chat(self, db, chat_id: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if row is None:
            raise Unknown(chat_id)
        return row

    def status(self, chat_id: str) -> sqlite3.Row:
        with self.connect() as db:
            return self.chat(db, chat_id)

    def say(
        self,
        chat_id: str,
        role: str,
        text: str,
        *,
        vi: str | None = None,
        image: tuple[str, bytes] | None = None,
        language: str = "",
    ) -> int:
        kind, data = image or (None, None)
        with self.writing() as db:
            if language:
                db.execute("UPDATE chats SET language = ? WHERE id = ?", (language, chat_id))
            row = (chat_id, role, text, vi, data, kind, self.stamp())
            return db.execute(
                """INSERT INTO messages (chat_id, role, text, vi, image, image_type, at)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                row,
            ).lastrowid

    def messages(self, chat_id: str) -> list[sqlite3.Row]:
        with self.connect() as db:
            self.chat(db, chat_id)
            query = "SELECT * FROM messages WHERE chat_id = ? ORDER BY id"
            return db.execute(query, (chat_id,)).fetchall()

    def log_call(self, chat_id: str, task: str, seconds: float, usage: dict, **more: str) -> None:
        tokens_out = usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
        row = (chat_id, self.stamp(), task, round(seconds, 2), usage.get("promptTokenCount", 0))
        with self.writing() as db:
            db.execute(
                """INSERT INTO calls (chat_id, at, task, seconds, tokens_in, tokens_out, tools,
                error) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (*row, tokens_out, more.get("tools", ""), more.get("error", "")),
            )

    # Công cụ của agent. Tên và tham số của các hàm này được khai cho mô hình ở tools.py.

    def owned(self, db, chat_id: str, order_id: str) -> Order:
        """Đơn của đúng người đã xác minh. Đơn không có và đơn của người khác trả lời như nhau."""
        customer = self.chat(db, chat_id)["customer_id"]
        if customer is None:
            raise Refused("verify the customer first with an order id and its phone number")
        order = self.order(db, id_key(order_id))
        if order is None or order.customer_id != customer:
            raise Refused("this customer has no such order")
        return order

    def allow(self, verdict: Verdict) -> None:
        if self.enforce and not verdict.ok:
            raise Refused(verdict.say("en"), verdict.say("vi"))

    def verify_customer(self, chat_id: str, order_id: str, phone: str) -> dict:
        with self.writing() as db:
            chat = self.chat(db, chat_id)
            query = """SELECT o.id, o.customer_id, c.phone FROM orders o
                JOIN customers c ON c.id = o.customer_id WHERE o.id = ?"""
            found = db.execute(query, (id_key(order_id),)).fetchone()
            right = found is not None and phone_key(found["phone"]) == phone_key(phone)
            if chat["failed_checks"] >= MAX_CHECKS:
                problem = "too many wrong tries in this chat, hand off to staff"
            elif not right:
                problem = "no order with this id and this phone number"
                query = "UPDATE chats SET failed_checks = failed_checks + 1 WHERE id = ?"
                db.execute(query, (chat_id,))
                self.note(db, AGENT, "wrong_check", chat_id, id_key(order_id))
            elif chat["customer_id"] not in (None, found["customer_id"]):
                problem = "this chat already belongs to another customer, open a new chat"
            else:
                problem = ""
                query = "UPDATE chats SET customer_id = ? WHERE id = ?"
                db.execute(query, (found["customer_id"], chat_id))
                self.note(db, AGENT, "verify_customer", chat_id, found["id"])
        if problem:
            raise Refused(problem)
        return self.facts(chat_id)

    def open_order(self, chat_id: str, order_id: str) -> dict:
        with self.writing() as db:
            order = self.owned(db, chat_id, order_id)
            self.note(db, AGENT, "open_order", chat_id, order.id)
            return self.view(order)

    def find_payment(self, chat_id: str, reference: str, amount: int) -> dict:
        """Ảnh biên lai chỉ giúp tìm giao dịch trong sổ của cửa hàng."""
        reference = id_key(reference)
        with self.writing() as db:
            customer = self.chat(db, chat_id)["customer_id"]
            if customer is None:
                raise Refused("verify the customer first with an order id and its phone number")
            query = """SELECT p.*, o.customer_id FROM payments p
                LEFT JOIN orders o ON o.id = p.order_id WHERE p.reference = ?"""
            found = db.execute(query, (reference,)).fetchone()
            told, seen = {"reference": reference, "result": "not in the shop's records"}, ""
            if found and found["customer_id"] == customer:
                told |= {"result": "found", "order_id": found["order_id"]}
                told |= {"status": found["status"], "amount": found["amount"]}
            elif found and found["order_id"]:
                seen = "giao dịch này thuộc đơn của khách khác"
            elif found and found["amount"] == amount:
                told |= {"result": "received, but not linked to any order: staff must link it"}
                told |= {"status": found["status"], "amount": amount}
            elif found:
                seen = "giao dịch chưa gắn với đơn nào, số tiền khách đưa không khớp"
            detail = {"told": told, "asked_amount": amount, "for_staff": seen}
            self.note(db, AGENT, "find_payment", chat_id, reference, **detail)
        return told

    def redeliver(self, chat_id: str, order_id: str) -> dict:
        with self.writing() as db:
            order = self.owned(db, chat_id, order_id)
            verdict = rules.redeliver(order, self.now())
            self.allow(verdict)
            self.note(db, AGENT, "redeliver", chat_id, order.id, why=verdict.why)
            if verdict.why == "same_code":  # vẫn là lần giao cũ, hạn trả lại không được tính lại
                return {"done": f"the same code was sent again to {order.delivery.masked}"}
            to = self.deliver(db, order, order.account or self.email(db, order), chat_id)
        return {"done": f"delivered to {to}"}

    def email(self, db, order: Order) -> str:
        query = "SELECT email FROM customers WHERE id = ?"
        return db.execute(query, (order.customer_id,)).fetchone()["email"]

    def deliver(self, db, order: Order, to: str, chat_id: str) -> str:
        # shortcut: giao hàng giả, chỉ ghi một dòng. Bản thật gọi nhà cung cấp thẻ ở đây.
        db.execute(
            """INSERT INTO deliveries (order_id, status, sent_to, at, chat_id)
            VALUES (?, ?, ?, ?, ?)""",
            (order.id, rules.DELIVERED, to, self.stamp(), chat_id),
        )
        return rules.Delivery(rules.DELIVERED, to, self.now()).masked

    def ask_staff(self, db, chat_id: str, kind: str, reason: str, **more) -> int:
        order_id, amount = more.get("order_id"), more.get("amount", 0)
        row = (chat_id, kind, order_id, reason, amount, more.get("account"), self.stamp())
        case = db.execute(
            """INSERT INTO cases (chat_id, kind, order_id, reason, amount, account, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            row,
        ).lastrowid
        self.note(db, AGENT, kind, chat_id, order_id or "", reason=reason, amount=amount)
        return case

    def request_refund(self, chat_id: str, order_id: str, reason: str) -> dict:
        with self.writing() as db:
            order = self.owned(db, chat_id, order_id)
            verdict = rules.refund(order, reason, self.now())
            self.allow(verdict)
            if any((r.kind, r.reason) == (REFUND, reason) for r in order.requests):
                raise Refused("this request already exists")  # chỉ gặp khi enforce=False
            amount = verdict.amount or order.amount
            self.ask_staff(db, chat_id, REFUND, reason, order_id=order.id, amount=amount)
        return {"done": "request sent, a staff member must approve it", "amount": amount}

    def request_recovery(self, chat_id: str, order_id: str, correct_account: str) -> dict:
        account = re.sub("[ .-]", "", correct_account)
        with self.writing() as db:
            order = self.owned(db, chat_id, order_id)
            verdict = rules.recover(order, self.now())
            self.allow(verdict)
            if self.enforce and not self.wrote(db, chat_id, order, account):
                raise Refused("the right account must be a number the customer wrote, ask for it")
            if account == order.account:
                raise Refused("this is the account the order already has, ask for the right one")
            if verdict.why == "fix_account":
                if account == verdict.data["account"]:
                    raise Refused("this request is already waiting for a staff member")
                query = (
                    "UPDATE cases SET account = ? WHERE order_id = ? AND kind = ? AND status = ?"
                )
                db.execute(query, (account, order.id, RECOVERY, rules.OPEN))
                self.note(db, AGENT, "fix_account", chat_id, order.id, account=account)
                return {"done": "the waiting request now has this account", "account": account}
            if any(r.kind == RECOVERY for r in order.requests):
                raise Refused("this request already exists")  # chỉ gặp khi enforce=False
            more = {"order_id": order.id, "account": account}
            self.ask_staff(db, chat_id, RECOVERY, verdict.why, **more)
        return {"done": "request sent, staff will try, without a guarantee", "account": account}

    def wrote(self, db, chat_id: str, order: Order, account: str) -> bool:
        """Chính khách đã viết nguyên số này, và đó không phải số điện thoại của họ."""
        query = "SELECT text FROM messages WHERE chat_id = ? AND role = ?"
        said = "\n".join(row["text"] for row in db.execute(query, (chat_id, CUSTOMER)))
        query = "SELECT phone FROM customers WHERE id = ?"
        phone = db.execute(query, (order.customer_id,)).fetchone()["phone"]
        whole = rf"(?<!\d){'[ .-]?'.join(account)}(?!\d)"
        return (
            account.isdecimal()
            and re.search(whole, said) is not None
            and phone_key(account) != phone_key(phone)
        )

    def hand_off(self, chat_id: str, reason: str) -> dict:
        if reason == EXCEPTION:
            raise Refused(
                "staff follow the same policy, so explain it kindly once more. "
                "Hand off only if the customer asks for a person"
            )
        with self.writing() as db:
            if self.chat(db, chat_id)["status"] == AGENT:
                db.execute("UPDATE chats SET status = 'staff' WHERE id = ?", (chat_id,))
                self.ask_staff(db, chat_id, HANDOFF, reason)
        return {"done": "a staff member will answer in this chat"}
