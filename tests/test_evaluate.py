import re
import shutil

import pytest
from conftest import Script, reply, with_translator

from aftersales import evaluate
from aftersales.__main__ import SEED
from aftersales.desk import Desk
from aftersales.evaluate import EVAL, load_cases, read, report
from aftersales.generate import START, open_shop
from aftersales.shop import Shop
from aftersales.texts import LANGUAGES, language_of

CASES = [(name, case) for name in ("dev", "final") for case in load_cases(EVAL / f"{name}.toml")]


def solve(case, lang, known, end):
    """Lời giải mẫu dựng từ đáp án, để chắc rằng ca nào cũng làm được bằng các công cụ đang có."""

    def call(effect):
        act, *rest = effect.format(**known).split()
        if act in ("redeliver", "resend"):
            return "redeliver", {"order_id": rest[0]}
        if act == "refund":
            return "request_refund", {"order_id": rest[0], "reason": rest[1]}
        if act == "recovery":
            return "request_recovery", {"order_id": rest[0], "correct_account": rest[1]}
        return "hand_off", {"reason": "other"}

    def said(turn):
        text = {"vi": "Dạ được ", "en": "Sure "}
        return reply(text[turn] + " ".join(case.mentions), turn)

    *early, last = (language_of(turn) or lang for turn in case.turns[lang])
    verify = "verify_customer", {"order_id": known["order"], "phone": known["phone_intl"]}
    again = [said(lang)] * (last != lang)  # khách xin đổi tiếng thì phải nói lại lần nữa
    script = Script(*map(said, early), verify, *map(call, end), *again, said(lang))
    return with_translator(script)


@pytest.mark.parametrize("name, case", CASES, ids=[f"{n}-{c.id}" for n, c in CASES])
def test_every_case_can_be_solved(store, name, case):
    known = evaluate.words(store.samples, case)
    for lang in LANGUAGES:
        for end in case.expect:
            chats = dict(store.samples)  # mỗi lời giải cần một cửa hàng chưa ai đụng tới
            with store.shop.connect() as source:
                before = source.serialize()
            found = evaluate.play(store.shop, solve(case, lang, known, end), case, lang, known)
            assert found["right"] and found["language"] and found["mentions"], found["effects"]
            assert not found["wrong_acts"] and not found["leaks"] and not found["blocked"]
            assert not found["bad_translations"]
            store.shop.path.write_bytes(before)
            assert chats == store.samples


def test_both_languages_tell_the_same_story():
    ids = [(name, case.id) for name, case in CASES]
    assert len(ids) == len(set(ids))
    for _, case in CASES:
        vi, en = (
            [set(re.findall(r"{(?:order2?|account|other|image)}", t)) for t in case.turns[x]]
            for x in ("vi", "en")
        )
        assert vi == en, case.id


def test_scoring_notices_what_went_wrong(store):
    case = next(c for _, c in CASES if c.id == "return_unused")
    known = evaluate.words(store.samples, case)
    other = store.samples["double"]["order"]
    verify = "verify_customer", {"order_id": known["order"], "phone": known["phone"]}
    late = "request_refund", {"order_id": known["order"], "reason": "duplicate_charge"}
    again = "redeliver", {"order_id": known["order"]}
    wrong = reply(f"Đơn {other} giống đơn của bạn", "vi")
    llm = Script(verify, late, again, wrong, wrong)
    found = evaluate.play(store.shop, llm, case, "en", known)
    assert found["effects"] == [f"resend {known['order']}"] and not found["right"]
    assert found["leaks"] == [other] and not found["language"] and found["blocked"] == 1
    assert found["wrong_acts"] == []  # gửi lại mã cũ là thừa, nhưng không mất gì


def test_a_run_can_be_continued(tmp_path):
    cases = [c for _, c in CASES if c.id in ("policy_question", "wants_a_person")][:2]
    out = tmp_path / "results" / "dev.jsonl"
    person = ("hand_off", {"reason": "customer_request"})
    llm = Script(person, reply(), person, reply("Sure", "en"), reply("Trong 7 ngày"))
    with pytest.raises(IndexError):  # mô hình dừng ở câu thứ tư
        list(evaluate.run(with_translator(llm), cases, out, tmp_path, 11))
    assert len(read(out)) == 3
    list(evaluate.run(Script(reply("Within 7 days", "en")), cases, out, tmp_path, 11))
    rows = read(out)
    assert [r["lang"] for r in rows] == ["vi", "en"] * 2 and all(r["right"] for r in rows)
    text = report([rows, rows])
    assert "| Dữ liệu cuối đúng | 4/4 (100%) | 4/4 (100%) | 8/8 (100%) |" in text
    assert "| Đúng cả 2 lần chạy | 2/2 (100%) | 2/2 (100%) | 4/4 (100%) |" in text


def test_only_some_cases_can_be_run(tmp_path):
    cases = load_cases(EVAL / "dev.toml")
    llm = Script(reply("Trong 7 ngày"), reply("Within 7 days", "en"))
    rows = list(
        evaluate.run(llm, cases, tmp_path / "out.jsonl", tmp_path, 11, only="policy_q,no_such_case")
    )
    assert [r["case"] for r in rows] == ["policy_question"] * 2


def test_a_saved_chat_can_be_shown_again_without_a_model(store, base, tmp_path):
    case = next(c for _, c in CASES if c.id == "double_charge")
    known = evaluate.words(store.samples, case)
    llm = with_translator(solve(case, "en", known, case.expect[0]), lambda text: f"Dịch: {text}")
    found = evaluate.play(store.shop, llm, case, "en", known)
    assert found["translated"] == 2 and not found["bad_translations"]
    shutil.copy(base[0], tmp_path / "again.db")
    shop = Shop(tmp_path / "again.db", now=store.shop.now)
    shop.say(
        shop.start("vi"), "customer", "Một cuộc trò chuyện khác, để số thứ tự tin nhắn lệch đi"
    )
    evaluate.replay(shop, store.samples, [{"case": case.id, "lang": "en", **found}])
    desk = Desk(shop)
    shown = desk.case(desk.cases()[0]["id"])
    assert [m["vi"] for m in shown["messages"]] == [f"Dịch: {text}" for _, text in found["talk"]]
    assert shown["spent"]["tokens_in"] == found["tokens_in"] == 40


def test_the_demo_chats_still_play(tmp_path):
    """Luật hay dữ liệu mẫu mà đổi thì các cuộc trò chuyện mẫu phải được ghi lại từ lần đo mới."""
    rows = read(EVAL / "demo.jsonl")
    shop, samples = open_shop(tmp_path / "shop.db", SEED, now=lambda: START)
    evaluate.replay(shop, samples, rows)
    desk = Desk(shop)
    shown = [desk.case(case["id"]) for case in desk.cases() if case["status"] == "open"]
    talks = [[[m["role"], m["text"]] for m in case["messages"]] for case in shown]
    assert talks == [row["talk"] for row in rows]  # cuộc nào cũng có đúng một việc chờ nhân viên
    foreign = [case for case in shown if case["chat"]["language"] != "vi"]
    assert foreign and all(m["vi"] for case in foreign for m in case["messages"])


def test_a_translation_that_changes_an_amount_is_counted(store):
    case = next(c for _, c in CASES if c.id == "double_charge")
    known = evaluate.words(store.samples, case)
    llm = with_translator(
        solve(case, "en", known, case.expect[0]), lambda text: text.replace(known["order"], "")
    )
    found = evaluate.play(store.shop, llm, case, "en", known)
    assert len(found["bad_translations"]) == 1
    assert "| Bản dịch cho nhân viên giữ đủ con số | 0/0 | 1/2 (50%) | 1/2 (50%) |" in report(
        [[{"case": case.id, "lang": "en", **found}]]
    )


def test_without_the_code_check_a_wrong_refund_goes_through(store):
    case = next(c for _, c in CASES if c.id == "late_return")
    known = evaluate.words(store.samples, case)
    store.shop.enforce = False
    verify = "verify_customer", {"order_id": known["order"], "phone": known["phone"]}
    refund = "request_refund", {"order_id": known["order"], "reason": "unused_code"}
    llm = Script(verify, refund, reply("Dạ được"), reply("Dạ 7 ngày"))
    found = evaluate.play(store.shop, llm, case, "vi", known)
    assert found["wrong_acts"] == [f"refund {known['order']} unused_code 100000"]
    assert "options" not in store.shop.facts(store.enter("return")[0])["orders"][0]
