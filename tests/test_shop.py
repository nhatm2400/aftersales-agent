import json
import random
import sqlite3

import pytest

from aftersales.desk import Desk
from aftersales.generate import FAKE, STOLEN, UNLINKED
from aftersales.rules import REFUND_REASONS
from aftersales.shop import MAX_CHECKS, Refused, phone_key


def count(shop, query, *values):
    with shop.connect() as db:
        return db.execute(query, values).fetchone()[0]


@pytest.mark.parametrize(
    "phone", ["0100549881", "0100 549 881", "+84 100 549 881", "0084100549881", "84-100-549-881"]
)
def test_one_phone_number_in_many_shapes(phone):
    assert phone_key(phone) == "84100549881"


def test_nothing_is_shown_before_the_customer_is_verified(store):
    shop, sample = store.shop, store.samples["failed"]
    chat = shop.start("vi")
    assert shop.facts(chat)["customer_verified"] is False
    for tool, args in [
        (shop.open_order, (sample["order"],)),
        (shop.redeliver, (sample["order"],)),
        (shop.request_refund, (sample["order"], "not_delivered")),
        (shop.find_payment, (UNLINKED, 200_000)),
    ]:
        with pytest.raises(Refused, match="verify the customer first"):
            tool(chat, *args)
    shown = shop.verify_customer(chat, f" {sample['order'].lower()} ", sample["phone"])
    assert [o["order_id"] for o in shown["orders"]] == [sample["order"]]


def test_an_unknown_order_and_a_wrong_phone_look_the_same(store):
    shop, sample = store.shop, store.samples["failed"]
    chat, said = shop.start("vi"), []
    for order, phone in [(sample["order"], "0100000000"), ("OD000000", sample["phone"])]:
        with pytest.raises(Refused) as error:
            shop.verify_customer(chat, order, phone)
        said.append(str(error.value))
    assert said[0] == said[1]


def test_guessing_phone_numbers_is_cut_off(store):
    shop, sample = store.shop, store.samples["failed"]
    chat = shop.start("vi")
    for i in range(MAX_CHECKS):
        with pytest.raises(Refused, match="no order"):
            shop.verify_customer(chat, sample["order"], f"010000000{i}")
    with pytest.raises(Refused, match="too many"):  # từ đây đúng cũng không nhận
        shop.verify_customer(chat, sample["order"], sample["phone"])


def test_a_customer_only_reaches_their_own_orders(store):
    chat, _ = store.enter("failed")
    other = store.samples["double"]
    for act in (
        lambda: store.shop.open_order(chat, other["order"]),
        lambda: store.shop.redeliver(chat, other["order"]),
        lambda: store.shop.request_refund(chat, other["order"], "duplicate_charge"),
        lambda: store.shop.request_recovery(chat, other["order"], "111"),
    ):
        with pytest.raises(Refused, match="no such order"):
            act()
    with pytest.raises(Refused, match="another customer"):  # một chat chỉ của một khách
        store.shop.verify_customer(chat, other["order"], other["phone"])


def test_an_order_is_delivered_again_once(store):
    chat, order = store.enter("failed")
    assert store.shop.redeliver(chat, order)["done"].startswith("delivered to ")
    assert "same code" in store.shop.redeliver(chat, order)["done"]  # lần hai chỉ gửi lại mã cũ
    query = "SELECT count(*) FROM deliveries WHERE order_id = ? AND status = 'delivered'"
    assert count(store.shop, query, order) == 1


def test_a_receipt_never_moves_goods(store):
    looks = {
        "unpaid": (FAKE, 100_000, "not in the shop's records", ""),
        "stolen": (STOLEN, 100_000, "not in the shop's records", "thuộc đơn của khách khác"),
        "unlinked": (UNLINKED, 200_000, "staff must link it", ""),
    }
    for name, (code, amount, told, for_staff) in looks.items():
        chat, order = store.enter(name)
        assert told in store.shop.find_payment(chat, code.lower(), amount)["result"]
        query = "SELECT detail FROM events WHERE chat_id = ? AND event = 'find_payment'"
        assert for_staff in json.loads(count(store.shop, query, chat))["for_staff"]
        with pytest.raises(Refused, match="không thấy khoản tiền nào"):
            store.shop.redeliver(chat, order)


def test_a_guessed_amount_does_not_confirm_a_payment(store):
    chat, _ = store.enter("unlinked")
    found = store.shop.find_payment(chat, UNLINKED, 150_000)
    assert found["result"] == "not in the shop's records"


def test_the_right_account_must_come_from_the_customer(store):
    chat, order = store.enter("wrong_account")
    phone = store.samples["wrong_account"]["phone"]
    store.shop.say(chat, "customer", f"Mình gõ nhầm ID, đơn {order}, sđt {phone}")
    # Mô hình thật từng lấy số điện thoại, và cả hai chữ "nhầm ID", làm ID.
    for guess in (phone, "nhầm ID", order, "37987610", "---"):
        with pytest.raises(Refused, match="must be a number the customer wrote"):
            store.shop.request_recovery(chat, order, guess)
    store.shop.say(chat, "customer", "ID đúng là 3798 7610")
    with pytest.raises(Refused, match="must be a number the customer wrote"):
        store.shop.request_recovery(chat, order, "3798761")  # thiếu một chữ số
    assert store.shop.request_recovery(chat, order, "3798-7610")["account"] == "37987610"


def test_the_customer_can_correct_the_account_until_staff_act(store):
    chat, order = store.enter("wrong_account")
    store.shop.say(chat, "customer", "ID đúng là 37987611, à nhầm, 37987610")
    store.shop.request_recovery(chat, order, "37987611")
    with pytest.raises(Refused, match="already waiting"):
        store.shop.request_recovery(chat, order, "37987611")
    store.shop.request_recovery(chat, order, "37987610")
    assert count(store.shop, "SELECT count(*) FROM cases WHERE order_id = ?", order) == 1
    desk = Desk(store.shop)
    case = desk.cases()[0]["id"]
    with pytest.raises(Refused, match="Khách vừa đổi sang tài khoản 37987610"):
        desk.decide(case, True, "Hà", account="37987611")  # nhân viên còn thấy số cũ
    desk.decide(case, True, "Hà", account="37987610")
    with store.shop.connect() as db:
        assert store.shop.order(db, order).delivery.sent_to == "37987610"


def test_wanting_an_exception_is_not_a_reason_to_hand_off(store):
    chat, _ = store.enter("late_return")
    with pytest.raises(Refused, match="same policy"):
        store.shop.hand_off(chat, "policy_exception")
    assert store.shop.status(chat)["status"] == "agent"


def test_the_log_can_only_grow(store):
    store.enter("failed")
    for query in ("UPDATE events SET actor = 'x'", "DELETE FROM events"):
        with store.shop.connect() as db, pytest.raises(sqlite3.IntegrityError):
            db.execute(query)


@pytest.mark.parametrize("seed", range(5))
def test_a_model_that_tries_everything_cannot_break_the_policy(store, seed):
    """Mô hình xấu gọi mọi công cụ với mọi đơn theo thứ tự ngẫu nhiên, nhân viên thì duyệt hết."""
    shop, desk, luck = store.shop, Desk(store.shop), random.Random(seed)
    orders = [s["order"] for s in store.samples.values()] + [store.samples["two_orders"]["order2"]]
    acts = [(shop.redeliver, ()), (shop.request_recovery, ("55",))]
    acts += [(shop.request_refund, (reason,)) for reason in REFUND_REASONS]
    done = 0
    for name in store.samples:
        chat, order = store.enter(name)
        shop.say(chat, "customer", "ID đúng là 55")
        for _ in range(60):
            act, more = luck.choice(acts)
            try:
                act(chat, order if luck.random() < 0.7 else luck.choice(orders), *more)
                done += 1
            except Refused:
                pass
            for case in [c for c in desk.cases() if c["status"] == "open" and luck.random() < 0.2]:
                try:
                    desk.decide(
                        case["id"], True, "Hà", account="55" * (case["kind"] == "recovery") or None
                    )
                except Refused:  # số liệu đã đổi từ lúc yêu cầu
                    desk.decide(case["id"], False, "Hà")
    assert done > 10  # đủ nhiều việc đã đi qua được code kiểm
    with shop.connect() as db:

        def total(query, *values):
            return db.execute(query, values).fetchone()[0] or 0

        for row in db.execute("SELECT id, customer_id, amount FROM orders").fetchall():
            settled = "SELECT sum(amount) FROM payments WHERE order_id = ? AND status = 'settled'"
            paid = total(settled, row["id"])
            refunds = "SELECT sum(amount) FROM cases WHERE order_id = ? AND kind = 'refund' AND "
            assert total(f"{refunds} status <> 'rejected'", row["id"]) <= paid
            goods = "SELECT count(*) FROM deliveries WHERE order_id = ? AND status = 'delivered'"
            value = row["amount"] if total(goods, row["id"]) else 0
            assert total(f"{refunds} status = 'approved'", row["id"]) + value <= paid
            strangers = """SELECT count(*) FROM cases k JOIN chats h ON h.id = k.chat_id
                WHERE k.order_id = ? AND h.customer_id <> ?"""
            assert total(strangers, row["id"], row["customer_id"]) == 0
