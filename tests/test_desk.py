import pytest
from conftest import Script

from aftersales.desk import Desk, numbers
from aftersales.gemini import LLMError
from aftersales.generate import STOLEN, UNLINKED
from aftersales.shop import Refused


def request(store, name="double", reason="duplicate_charge", language="vi"):
    chat, order = store.enter(name, language)
    store.shop.request_refund(chat, order, reason)
    desk = Desk(store.shop)
    return desk, desk.cases()[0]["id"], chat


def last(store, chat):
    return store.shop.messages(chat)[-1]


def test_staff_see_the_evidence_and_approve_once(store):
    desk, case, chat = request(store, language="en")
    shown = desk.case(case)
    [order] = shown["orders"]
    assert (order["paid"], order["refunded"], shown["case"]["amount"]) == (498_000, 0, 249_000)
    assert order["verdict"]["ok"] and order["verdict"]["clause"].startswith("P3. Cửa hàng nhận")
    desk.decide(case, True, "Hà", "khớp sao kê")
    told = last(store, chat)
    assert "approved a refund of 249,000 VND" in told["text"] and "249.000 đ" in told["vi"]
    with pytest.raises(Refused, match="Hà đã xử lý"):
        desk.decide(case, False, "Bình")
    assert desk.case(case)["orders"][0]["refunded"] == 249_000


def test_a_returned_code_stops_working_after_approval(store):
    desk, case, _ = request(store, "return", "unused_code")
    desk.decide(case, True, "Hà")
    [order] = desk.case(case)["orders"]
    assert [d["status"] for d in order["deliveries"]] == ["cancelled"]


def test_approval_looks_at_the_data_again(store):
    desk, case, chat = request(store, "return", "unused_code")
    with store.shop.writing() as db:  # khách nạp mã trong lúc chờ duyệt
        db.execute(
            "UPDATE deliveries SET redeemed_at = ? WHERE order_id = ?",
            ("2026-12-10T09:59:00+07:00", store.samples["return"]["order"]),
        )
    assert desk.case(case)["orders"][0]["verdict"]["ok"] is False
    with pytest.raises(Refused, match="mã đã được nạp lúc 2026-12-10 09:59"):
        desk.decide(case, True, "Hà")
    desk.decide(case, False, "Hà")
    assert "không duyệt" in last(store, chat)["text"]


def test_a_slow_desk_does_not_cost_the_customer_the_deadline(store, monkeypatch):
    desk, case, _ = request(store, "old_policy", "unused_code")
    later = store.shop.now().replace(day=30)
    monkeypatch.setattr(store.shop, "now", lambda: later)
    desk.decide(case, True, "Hà")


def test_a_top_up_moves_to_the_right_account(store):
    chat, order = store.enter("wrong_account")
    store.shop.say(chat, "customer", "ID đúng là 86155619")
    store.shop.request_recovery(chat, order, "86155619")
    desk = Desk(store.shop)
    desk.decide(desk.cases()[0]["id"], True, "Hà", account="86155619")
    assert "86155619" in last(store, chat)["text"]
    with store.shop.connect() as db:
        assert store.shop.order(db, order).delivery.sent_to == "86155619"


def test_closing_a_handoff_gives_the_chat_back(store):
    chat, _ = store.enter("stuck")
    store.shop.hand_off(chat, "payment_problem")
    desk = Desk(store.shop)
    [case] = desk.cases()[:1]
    assert [o["id"] for o in desk.case(case["id"])["orders"]] == [store.samples["stuck"]["order"]]
    desk.decide(case["id"], True, "Hà")
    assert store.shop.status(chat)["status"] == "agent"


def handed_off(store, name, reference, amount=100_000):
    chat, order = store.enter(name)
    store.shop.find_payment(chat, reference, amount)
    store.shop.hand_off(chat, "payment_problem")
    desk = Desk(store.shop)
    return desk, desk.cases()[0]["id"], chat, order


def test_staff_link_a_payment_that_had_no_order(store):
    desk, case, chat, order = handed_off(store, "unlinked", UNLINKED, 200_000)
    desk.link(case, UNLINKED, order, "Hà")
    [shown] = desk.case(case)["orders"]
    assert shown["paid"] == 200_000 and [d["status"] for d in shown["deliveries"]] == ["delivered"]
    assert "tìm thấy khoản 200.000 đ" in last(store, chat)["text"]
    with pytest.raises(Refused, match="không còn trống"):
        desk.link(case, UNLINKED, order, "Bình")
    assert len(desk.case(case)["orders"][0]["deliveries"]) == 1


@pytest.mark.parametrize(
    "name, reference", [("stolen", STOLEN), ("unpaid", UNLINKED), ("unpaid", "TX1")]
)
def test_only_a_free_payment_of_the_right_amount_can_be_linked(store, name, reference):
    desk, case, _, order = handed_off(store, name, reference)
    with pytest.raises(Refused, match="không còn trống"):
        desk.link(case, reference, order, "Hà")
    [shown] = desk.case(case)["orders"]
    assert shown["payments"] == shown["deliveries"] == []


def test_a_payment_is_not_linked_to_an_order_of_someone_else(store):
    desk, case, _, _ = handed_off(store, "failed", UNLINKED, 200_000)
    with pytest.raises(Refused):
        desk.link(case, UNLINKED, store.samples["unlinked"]["order"], "Hà")


def test_a_name_is_needed_to_decide(store):
    desk, case, _ = request(store)
    with pytest.raises(Refused, match="Ghi tên"):
        desk.decide(case, True, "  ")


def test_the_chat_is_translated_for_staff_once(store):
    desk, case, chat = request(store, language="en")
    store.shop.say(chat, "customer", "You charged me twice")
    store.shop.say(chat, "agent", "Let me check")
    rows = [{"id": 0, "text": "Bạn trừ tiền tôi hai lần"}, {"id": 999, "text": "lạ"}]
    desk.llm = Script(("submit", {"translations": rows}))
    assert desk.translate(chat) == 1
    assert [m["vi"] for m in store.shop.messages(chat)] == ["Bạn trừ tiền tôi hai lần", None]
    vietnamese = store.enter("failed")[0]
    store.shop.say(vietnamese, "customer", "Chưa có mã")
    assert desk.translate(vietnamese) == 0  # không gọi mô hình


def test_staff_write_vietnamese_and_the_customer_reads_english(store):
    desk, _, chat = request(store, language="en")
    desk.llm = Script(("submit", {"text": "We refunded 249,000 VND for OD123456."}))
    desk.reply(chat, "Hà", "Bên mình đã hoàn 249.000 đ cho đơn OD123456.")
    told = last(store, chat)
    assert told["role"] == "staff" and told["text"].startswith("We refunded")
    assert told["vi"].startswith("Bên mình đã hoàn")


@pytest.mark.parametrize("bad", ["We refunded 429,000 VND.", "We refunded you.", ""])
def test_a_translation_with_other_numbers_is_not_sent(store, bad):
    desk, _, chat = request(store, language="en")
    desk.llm = Script(("submit", {"text": bad}))
    with pytest.raises(Refused, match="lệch con số"):
        desk.reply(chat, "Hà", "Bên mình đã hoàn 249.000 đ.")
    assert not [m for m in store.shop.messages(chat) if m["role"] == "staff"]


def test_staff_can_always_reach_the_customer(store):
    desk, _, chat = request(store, language="en")
    with pytest.raises(Refused, match="không gọi mô hình"):
        desk.reply(chat, "Hà", "Chào bạn")
    desk.llm = Script(LLMError("đã hết quota"))
    with pytest.raises(Refused, match="Chưa dịch được: đã hết quota"):
        desk.reply(chat, "Hà", "Chào bạn")
    desk.reply(chat, "Hà", "Hello, we are on it.", translate=False)
    assert last(store, chat)["text"] == "Hello, we are on it."


def test_numbers_are_compared_without_separators():
    assert numbers("Hoàn 249.000 đ cho OD123456, 3 đến 5 ngày") == numbers("249,000 VND OD123456")
