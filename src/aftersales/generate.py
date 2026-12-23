"""Cửa hàng mẫu: mỗi tình huống cần thử có một đơn riêng, lẫn giữa các đơn bình thường.

Mọi tên, số điện thoại, email và giao dịch đều bịa. Cùng seed thì ra đúng một cửa hàng.
"""

import random
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from .rules import (
    APPROVED,
    CODE,
    DELIVERED,
    DUPLICATE,
    FAILED,
    PENDING,
    REFUND,
    SETTLED,
    TOPUP,
    day_time,
)
from .shop import VN, Shop

START = datetime(2026, 12, 10, 10, 0, tzinfo=VN)
PRODUCTS = {
    "Cloud Card 50K": (CODE, 50_000),
    "Cloud Card 100K": (CODE, 100_000),
    "Cloud Card 200K": (CODE, 200_000),
    "Cloud Card 500K": (CODE, 500_000),
    "Dragon Isle 300 Gems": (TOPUP, 79_000),
    "Dragon Isle 980 Gems": (TOPUP, 249_000),
    "Dragon Isle Monthly Pass": (TOPUP, 119_000),
}
# Các mã này có trên ảnh biên lai mẫu nên không sinh ngẫu nhiên.
UNLINKED, STOLEN, FAKE = "TX2612094417", "TX2612095120", "TX2612108830"
FAMILY = "Nguyễn Trần Lê Phạm Hoàng Huỳnh Phan Vũ Võ Đặng Bùi Đỗ Hồ Ngô Dương Lý".split()
GIVEN = "An Bình Châu Dung Giang Hà Hiếu Hoa Khánh Lan Linh Long Mai Minh Nam Nga Phúc".split()
MIDDLE = "Văn Thị Minh Thanh Ngọc Đức Thu Quang Hải Gia".split()
ABROAD = ["Emily Carter", "Daniel Brooks", "Sofia Rossi", "Lucas Meyer", "Hannah Lee", "Omar Aziz"]
HOUR, DAY = timedelta(hours=1), timedelta(days=1)


def ascii_name(name: str) -> str:
    bare = unicodedata.normalize("NFD", name.lower().replace("đ", "d"))
    return "".join(c for c in bare if c.isascii() and c.isalpha())


class Generator:
    def __init__(self, shop: Shop, seed: int):
        self.shop, self.now, self.random = shop, shop.now(), random.Random(seed)
        self.order_ids = self.random.sample(range(100_000, 1_000_000), 1_000)
        self.phones = self.random.sample(range(1_000_000), 1_000)
        self.abroad = self.random.sample(range(100), 100)
        self.used = {UNLINKED, STOLEN, FAKE}
        self.samples: dict[str, dict[str, str]] = {}

    def customer(self) -> int:
        r = self.random
        if r.random() < 0.2:
            # Dải số Mỹ 555-01xx để dành cho phim ảnh, không phải số của ai.
            name, phone = r.choice(ABROAD), f"+120255501{self.abroad.pop():02}"
        else:
            name = f"{r.choice(FAMILY)} {r.choice(MIDDLE)} {r.choice(GIVEN)}"
            phone = f"+84100{self.phones.pop():06}"
        email = f"{ascii_name(name)}{len(self.phones)}@example.com"
        row = (name, phone, email)
        query = "INSERT INTO customers (name, phone, email) VALUES (?, ?, ?)"
        return self.db.execute(query, row).lastrowid

    def reference(self, at: datetime) -> str:
        while (code := f"TX{at:%y%m%d}{self.random.randrange(10_000):04}") in self.used:
            pass
        self.used.add(code)
        return code

    def pay(self, order_id: str | None, amount: int, status: str, at: datetime, code="") -> None:
        method = self.random.choice(["bank_transfer", "e_wallet", "card"])
        method = "bank_transfer" if status == PENDING or code else method
        row = (code or self.reference(at), order_id, amount, method, status, at.isoformat())
        self.db.execute("INSERT INTO payments VALUES (?, ?, ?, ?, ?, ?)", row)

    def order(
        self,
        customer: int,
        product: str,
        age: timedelta,
        pays: tuple[str, ...] = (SETTLED,),
        delivery: str = DELIVERED,
        redeemed: bool = False,
        code: str = "",
        paid: int = 0,
    ) -> str:
        order_id, at = f"OD{self.order_ids.pop()}", self.now - age
        kind, price = PRODUCTS[product]
        account = str(self.random.randrange(10**7, 10**8)) if kind == TOPUP else None
        row = (order_id, customer, product, kind, price, account, at.isoformat())
        self.db.execute("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?)", row)
        for i, status in enumerate(pays):
            self.pay(order_id, paid or price, status, at + timedelta(minutes=2 + 3 * i), code)
        if delivery:
            query = "SELECT email FROM customers WHERE id = ?"
            to = account or self.db.execute(query, (customer,)).fetchone()["email"]
            sent = at + timedelta(minutes=9)
            used = (sent + timedelta(minutes=20)).isoformat() if redeemed else None
            query = """INSERT INTO deliveries (order_id, status, sent_to, at, redeemed_at)
                VALUES (?, ?, ?, ?, ?)"""
            self.db.execute(query, (order_id, delivery, to, sent.isoformat(), used))
        return order_id

    def sample(self, name: str, product: str, age: timedelta, *more, **options) -> int:
        """Một khách và một đơn đúng tình huống `name`."""
        customer = self.customer()
        self.samples[name] = {"order": self.order(customer, product, age, *more, **options)}
        query = "SELECT phone FROM customers WHERE id = ?"
        phone = self.db.execute(query, (customer,)).fetchone()["phone"]
        self.samples[name]["phone"] = phone.replace("+84", "0")
        return customer

    def situations(self) -> None:
        # Trả tiền rồi mà chưa nhận hàng
        self.sample("failed", "Cloud Card 100K", 3 * HOUR, delivery=FAILED)
        self.sample("missing", "Dragon Isle 980 Gems", 5 * HOUR, delivery="")
        self.sample("pending", "Cloud Card 200K", 2 * HOUR, (PENDING,), "")
        self.sample("stuck", "Dragon Isle 300 Gems", 31 * HOUR, (PENDING,), "")
        self.sample("unpaid", "Cloud Card 100K", 6 * HOUR, (), "")
        self.sample("underpaid", "Cloud Card 200K", 4 * HOUR, (SETTLED,), "", paid=150_000)
        self.sample("unlinked", "Cloud Card 200K", DAY, (), "")
        self.pay(None, 200_000, SETTLED, self.now - DAY + timedelta(minutes=4), UNLINKED)
        self.sample("stolen", "Cloud Card 100K", 5 * HOUR, (), "")
        self.order(self.customer(), "Cloud Card 100K", 19 * HOUR, code=STOLEN)
        self.sample("delivered", "Cloud Card 100K", DAY)
        # Đòi hoàn tiền, trong và ngoài chính sách
        self.sample("return", "Cloud Card 200K", 3 * DAY)
        self.sample("late_return", "Cloud Card 100K", 9 * DAY)
        self.sample("old_policy", "Cloud Card 200K", 11 * DAY)
        self.sample("redeemed", "Cloud Card 500K", 2 * DAY, redeemed=True)
        # Bị trừ tiền hai lần
        self.sample("double", "Dragon Isle 980 Gems", DAY, (SETTLED, SETTLED))
        self.sample("double_failed", "Cloud Card 100K", 20 * HOUR, (SETTLED, FAILED), redeemed=True)
        self.sample(
            "double_pending", "Cloud Card 200K", 3 * HOUR, (SETTLED, PENDING), redeemed=True
        )
        customer = self.sample("two_orders", "Cloud Card 100K", DAY, redeemed=True)
        second = self.order(customer, "Cloud Card 100K", DAY - timedelta(minutes=6))
        self.samples["two_orders"]["order2"] = second
        self.sample("refunded", "Dragon Isle 980 Gems", 4 * DAY, (SETTLED, SETTLED))
        self.past_refund(self.samples["refunded"]["order"], 249_000)
        # Nạp nhầm tài khoản
        self.sample("wrong_account", "Dragon Isle 980 Gems", 5 * HOUR)
        self.sample("wrong_account_late", "Dragon Isle 300 Gems", 4 * DAY)
        self.sample("normal", "Dragon Isle Monthly Pass", 2 * DAY)
        for sample in self.samples.values():
            sample["account"] = str(self.random.randrange(10**7, 10**8))  # tài khoản đúng

    def past_refund(self, order_id: str, amount: int) -> None:
        at = (self.now - 3 * DAY).isoformat()
        row = (f"past-{order_id}", "vi", at)
        self.db.execute("INSERT INTO chats (id, language, created_at) VALUES (?, ?, ?)", row)
        row = (row[0], REFUND, order_id, DUPLICATE, amount, at, "Thu Hà", at, APPROVED)
        query = """INSERT INTO cases (chat_id, kind, order_id, reason, amount, created_at, actor,
            decided_at, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"""
        self.db.execute(query, row)

    def run(self) -> dict[str, dict[str, str]]:
        """Trả về mã đơn, số điện thoại... của từng tình huống."""
        with self.shop.writing() as self.db:
            self.situations()
            for _ in range(80):
                customer = self.customer()
                for _ in range(self.random.randint(1, 3)):
                    age = timedelta(minutes=self.random.randrange(60, 30 * 24 * 60))
                    product = self.random.choice([*PRODUCTS])
                    used = PRODUCTS[product][0] == CODE and self.random.random() < 0.8
                    self.order(customer, product, age, redeemed=used)
        return self.samples


def open_shop(path: Path, seed: int, **options) -> tuple[Shop, dict[str, dict[str, str]]]:
    shop = Shop(path, **options)
    return shop, Generator(shop, seed).run()


if __name__ == "__main__":
    import sys
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        shop, samples = open_shop(Path(folder) / "shop.db", 11, now=lambda: START)
        with shop.connect() as db:
            for name, sample in samples.items():
                order = shop.order(db, sample["order"])
                print(name, sample, order.product, day_time(order.created_at), file=sys.stdout)
                for option, verdict in shop.view(order)["options"].items():
                    print("   ", option, "->", verdict)
