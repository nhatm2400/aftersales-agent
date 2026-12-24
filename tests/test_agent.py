import json

import pytest
from conftest import Script, reply

from aftersales.agent import MAX_STEPS, answer
from aftersales.gemini import LLMError
from aftersales.tools import run


def talk(store, llm, *turns, language="vi", image=None):
    chat = store.shop.start(language)
    for turn in turns:
        store.shop.say(chat, "customer", turn, image=image)
        answer(store.shop, llm, chat)
    return chat, store.shop.messages(chat)


def test_a_whole_conversation(store):
    sample = store.samples["failed"]
    llm = Script(
        reply("Bạn cho mình mã đơn và số điện thoại nhé."),
        ("verify_customer", {"order_id": sample["order"], "phone": sample["phone"]}),
        ("redeliver", {"order_id": sample["order"]}),
        reply("Mình đã gửi lại mã rồi nhé."),
    )
    chat, messages = talk(store, llm, "Chưa nhận được mã", f"{sample['order']} {sample['phone']}")
    assert [m["role"] for m in messages] == ["customer", "agent"] * 2
    system, contents, _ = llm.seen[-1]
    results = [
        p["functionResponse"] for c in contents for p in c["parts"] if "functionResponse" in p
    ]
    assert [r["name"] for r in results] == ["verify_customer", "redeliver"]
    assert results[1]["response"]["done"].startswith("delivered to ") and results[1]["id"] == "c0"
    assert '"customer_verified": false' in system  # số liệu trong lời dặn là lúc bắt đầu lượt
    with store.shop.connect() as db:
        calls = db.execute("SELECT task, tokens_in, tokens_out, tools FROM calls").fetchall()
    assert [c["tools"] for c in calls] == ["reply", "verify_customer", "redeliver", "reply"]
    assert calls[0]["tokens_in"] == 10 and calls[0]["tokens_out"] == 3


def test_every_turn_reads_fresh_facts(store):
    chat, order = store.enter("failed")
    for _ in range(2):
        store.shop.say(chat, "customer", "Sao rồi?")
        llm = Script(reply())
        answer(store.shop, llm, chat)
        facts = json.loads(llm.seen[0][0].split("# Facts\n")[1].split("\n")[0])
        last = facts["orders"][0]["delivery"]["status"]
        assert last == ("failed" if _ == 0 else "delivered")
        store.shop.redeliver(chat, order)


def test_a_reply_written_before_the_results_is_not_sent(store):
    sample = store.samples["failed"]
    args = {"order_id": sample["order"], "phone": sample["phone"]}
    llm = Script([("verify_customer", args), reply("Đã giao!")], reply("Đơn của bạn giao hỏng."))
    _, messages = talk(store, llm, "alo")
    assert [m["text"] for m in messages] == ["alo", "Đơn của bạn giao hỏng."]


@pytest.mark.parametrize(
    "bad", [reply(""), reply("Hola", "es"), ("delete_all", {}), ("redeliver", {}), []]
)
def test_a_bad_call_is_explained_to_the_model(store, bad):
    llm = Script(bad, reply("Chào bạn"))
    _, messages = talk(store, llm, "alo")
    assert messages[-1]["text"] == "Chào bạn"
    last = llm.seen[-1][1][-1]["parts"][0]
    assert "text" in last or "refused" in last["functionResponse"]["response"]


def test_the_reply_follows_the_language_of_the_customer(store):
    llm = Script(
        reply("Chào bạn, mình đang xem đơn."), reply("Hi, I am looking at your order.", "en")
    )
    chat, messages = talk(store, llm, "I paid but nothing arrived yet")
    assert messages[-1]["text"].startswith("Hi") and store.shop.status(chat)["language"] == "en"
    assert "Reply in English." in llm.seen[0][0]
    store.shop.say(chat, "customer", "OD123456")  # không rõ tiếng gì thì theo tiếng đang dùng
    llm = Script(reply("Let me check it for you.", "en"))
    answer(store.shop, llm, chat)
    assert "Reply in English." in llm.seen[0][0]


def test_a_customer_may_ask_for_another_language(store):
    hello = reply("Chào bạn, mình xem đơn rồi nhé.")
    llm = Script(hello, hello)  # lượt sau khách vẫn viết tiếng Anh, nhưng đã xin tiếng Việt
    turns = "Can you please reply to me in Vietnamese?", "Thanks, what is the status of my order?"
    _, messages = talk(store, llm, *turns, language="en")
    assert [m["text"][:8] for m in messages[1::2]] == ["Chào bạn"] * 2


def test_a_model_that_insists_on_another_language_is_believed(store):
    llm = Script(*[reply("Chào bạn, mình xem đơn rồi nhé.")] * 2)
    _, messages = talk(store, llm, "Can you please reply to me in my mother tongue?", language="en")
    assert messages[-1]["text"].startswith("Chào bạn")


def test_the_text_must_match_the_language_it_claims(store):
    llm = Script(
        reply("Chào bạn, mình đã gửi lại mã rồi nhé.", "en"), reply("I sent your code again.", "en")
    )
    _, messages = talk(store, llm, "I paid but I have no code", language="en")
    assert messages[-1]["text"] == "I sent your code again."


def test_going_in_circles_ends_with_a_person(store):
    llm = Script(*[("hand_off", {"reason": "bored"})] * MAX_STEPS)
    chat, messages = talk(store, llm, "hello", language="en")
    assert messages[-1]["role"] == "notice" and "staff member" in messages[-1]["text"]
    assert store.shop.status(chat)["status"] == "staff"


def test_an_error_of_the_model_is_logged_and_raised(store):
    with pytest.raises(LLMError):
        talk(store, Script(LLMError("đã hết quota")), "alo")
    with store.shop.connect() as db:
        assert db.execute("SELECT error FROM calls").fetchone()[0] == "đã hết quota"


def test_the_model_sees_the_receipt_and_who_wrote_what(store):
    chat = store.shop.start("vi")
    store.shop.say(chat, "customer", "Biên lai", image=("image/png", b"123"))
    store.shop.say(chat, "notice", "Đã chuyển")
    store.shop.say(chat, "staff", "Chào bạn")
    store.shop.say(chat, "customer", "Còn đó không?")
    llm = Script(reply())
    answer(store.shop, llm, chat)
    first, middle, last = llm.seen[0][1]
    assert first["parts"][1] == {"inlineData": {"mimeType": "image/png", "data": "MTIz"}}
    said = [p["text"] for p in middle["parts"]]
    assert said == ["(automatic notice) Đã chuyển", "(staff member) Chào bạn"]
    assert last == {"role": "user", "parts": [{"text": "Còn đó không?"}]}


def test_arguments_in_odd_shapes_are_understood(store):
    chat, _ = store.enter("unlinked")
    for amount in ("200.000", "200,000 VND", 200000.0, 200000):
        found = run(
            store.shop, chat, "find_payment", {"reference": "tx-2612094417", "amount": amount}
        )
        assert "staff must link it" in found["result"], amount
    refused = run(store.shop, chat, "request_refund", {"order_id": "OD1", "reason": "trừ hai lần"})
    assert "must be one of duplicate_charge" in refused["refused"]
