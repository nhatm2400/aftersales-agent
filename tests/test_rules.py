import re
from dataclasses import replace
from datetime import timedelta

import pytest

from aftersales import rules
from aftersales.generate import DAY, HOUR, START
from aftersales.rules import CODE, TOPUP, Delivery, Order, Payment, Request


def verdicts(store, name):
    with store.shop.connect() as db:
        order = store.shop.order(db, store.samples[name]["order"])
    return " | ".join(
        "yes " * v.ok + v.why + f" {v.amount}" * bool(v.amount)
        for v in rules.options(order, START).values()
    )


# Thứ tự: giao lại, hoàn khoản dư, hoàn đơn chưa giao, trả mã chưa nạp, chuyển tài khoản.
@pytest.mark.parametrize(
    "name, expected",
    {
        "failed": "yes not_received | no_extra | yes not_received 100000 | no_code",
        "missing": "yes not_received | no_extra | yes not_received 249000 | top_up_done"
        " | yes change_account",
        "pending": "pending | no_extra | pending | no_code",
        "stuck": "stuck | no_extra | stuck | top_up_done | stuck",
        "unpaid": "unpaid | no_extra | unpaid | no_code",
        "underpaid": "underpaid | no_extra | underpaid | no_code",
        "unlinked": "unpaid | no_extra | unpaid | no_code",
        "stolen": "unpaid | no_extra | unpaid | no_code",
        "delivered": "yes same_code | no_extra | delivered | yes unused 100000",
        "return": "yes same_code | no_extra | delivered | yes unused 200000",
        "late_return": "yes same_code | no_extra | delivered | return_late",
        "old_policy": "yes same_code | no_extra | delivered | yes unused 200000",
        "redeemed": "redeemed | no_extra | delivered | redeemed",
        "double": "delivered | yes extra 249000 | delivered | top_up_done | yes wrong_account",
        "double_failed": "redeemed | no_extra | delivered | redeemed",
        "double_pending": "redeemed | extra_pending | delivered | redeemed",
        "two_orders": "redeemed | no_extra | delivered | redeemed",
        "refunded": "delivered | done | delivered | top_up_done | recover_late",
        "wrong_account": "delivered | no_extra | delivered | top_up_done | yes wrong_account",
        "wrong_account_late": "delivered | no_extra | delivered | top_up_done | recover_late",
    }.items(),
)
def test_every_situation(store, name, expected):
    assert verdicts(store, name) == expected


def order(kind=CODE, age=HOUR, paid=(100_000,), sent=None, requests=(), **more):
    at = START - age
    payments = tuple(Payment(f"TX{i}", p, "card", "settled", at) for i, p in enumerate(paid))
    deliveries = (Delivery("delivered", "a@example.com", START - sent),) if sent else ()
    account = "123" if kind == TOPUP else None
    head = ("OD1", 1, "Cloud Card 100K", kind, 100_000, account, at)
    return Order(*head, payments, deliveries, tuple(requests), **more)


def test_the_return_window_closes_after_exactly_seven_days():
    fresh = order(age=8 * DAY, sent=7 * DAY)
    assert rules.refund(fresh, "unused_code", START).why == "unused"
    late = order(age=8 * DAY, sent=7 * DAY + timedelta(seconds=1))
    assert rules.refund(late, "unused_code", START).why == "return_late"


def test_an_order_follows_the_policy_of_the_day_it_was_placed():
    assert order(age=9 * DAY).policy.version == "2026-12"  # đặt ngày 1/12
    assert order(age=10 * DAY).policy.version == "2026-01"
    assert "14 days" in order(age=10 * DAY).policy.clauses()["P5"]
    assert "7 ngày" in order(age=9 * DAY).policy.clauses("vi")["P5"]


def test_the_price_of_an_order_is_refunded_only_once():
    asked = Request("refund", "not_delivered", 100_000, "open")
    waiting = order(requests=[asked])
    assert rules.redeliver(waiting, START).why == "waiting"
    assert rules.refund(waiting, "unused_code", START).why == "waiting"
    paid_back = replace(waiting, requests=(replace(asked, status="approved"),))
    assert rules.redeliver(paid_back, START).why == "done"
    assert rules.refund(paid_back, "not_delivered", START).why == "done"
    declined = replace(waiting, requests=(replace(asked, status="rejected"),))
    assert rules.refund(declined, "not_delivered", START).why == "declined"
    assert rules.redeliver(declined, START).ok  # bị từ chối hoàn tiền thì vẫn được giao lại


def test_an_extra_payment_is_refunded_apart_from_the_order():
    asked = Request("refund", "not_delivered", 100_000, "approved")
    twice = order(paid=(100_000, 100_000), requests=[asked])
    assert rules.refund(twice, "duplicate_charge", START).amount == 100_000
    parts = order(paid=(40_000, 60_000))  # trả làm hai lần, không phải trừ hai lần
    assert rules.refund(parts, "duplicate_charge", START).why == "no_extra"


def test_moving_to_another_account_stops_the_old_delivery():
    asked = Request("recovery", "change_account", 0, "open", "55")
    waiting = order(TOPUP, requests=[asked])
    assert rules.redeliver(waiting, START).why == "waiting"
    assert rules.recover(waiting, START).why == "fix_account"
    moved = order(TOPUP, requests=[replace(asked, status="approved")])
    assert rules.recover(moved, START).why == "done"


def test_reasons_are_written_for_both_readers():
    verdict = rules.refund(order(paid=(100_000, 100_000)), "duplicate_charge", START)
    assert verdict.say() == "the shop received 200,000 VND for an order of 100,000 VND"
    assert verdict.say("vi") == "cửa hàng nhận 200.000 đ cho đơn 100.000 đ"
    for clause, english, vietnamese in rules.REASONS.values():
        assert clause in rules.CLAUSES
        fields = [set(re.findall(r"{(\w+)}", text)) for text in (english, vietnamese)]
        assert fields[0] == fields[1]
