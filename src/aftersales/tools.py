"""Các công cụ mô hình được gọi: khai báo, kiểm tham số, rồi chuyển cho `Shop`."""

import re

from .rules import REFUND_REASONS
from .shop import EXCEPTION, HANDOFF_REASONS, Refused, Shop
from .texts import LANGUAGES


def tool(name: str, description: str, **parameters: dict) -> dict:
    schema = {"type": "object", "properties": parameters, "required": list(parameters)}
    return {"name": name, "description": description, "parameters": schema}


def string(description: str, *choices: str) -> dict:
    """Chỗ nào chọn được từ danh sách thì khai danh sách, để tiếng của khách không lọt vào."""
    spec = {"type": "string", "description": description}
    return spec | {"enum": [*choices]} if choices else spec


ORDER = string("Order id, like OD123456")

TOOLS = [
    tool(
        "verify_customer",
        "Check who the customer is. Returns their order and what may be done with it.",
        order_id=ORDER,
        phone=string("Phone number of that order, as the customer wrote it"),
    ),
    tool("open_order", "Open another order of the verified customer.", order_id=ORDER),
    tool(
        "find_payment",
        "Look for a payment in the shop's records by the reference on a receipt.",
        reference=string("Transaction reference, like TX1234567890"),
        amount={"type": "integer", "description": "Amount in VND"},
    ),
    tool(
        "redeliver",
        "Deliver a paid order that never arrived, or send an unused code to the same email again.",
        order_id=ORDER,
    ),
    tool(
        "request_refund",
        "Ask staff to approve a refund. The shop sets the amount.",
        order_id=ORDER,
        reason=string(
            "duplicate_charge: the shop received more than the price of the order. "
            "not_delivered: paid, never delivered, and the customer wants the money instead. "
            "unused_code: the customer returns a delivered code that was not redeemed.",
            *REFUND_REASONS,
        ),
    ),
    tool(
        "request_recovery",
        "Ask staff to move a top-up from a wrong game account to the right one.",
        order_id=ORDER,
        correct_account=string("The right game account id, given by the customer"),
    ),
    tool(
        "hand_off",
        "Give this chat to a staff member. Then tell the customer with reply.",
        reason=string(
            "Why a person is needed. customer_request: the customer asks to talk to a person. "
            "policy_exception: the customer only wants something the policy does not allow.",
            *HANDOFF_REASONS,
            EXCEPTION,
        ),
    ),
    tool(
        "reply",
        "Send a message to the customer and wait for their answer.",
        language=string("Language the customer writes in", *LANGUAGES),
        text=string("The message"),
    ),
]
SPECS = {t["name"]: t["parameters"]["properties"] for t in TOOLS}


def clean(name: str, args: dict) -> dict:
    """Mô hình có lúc đưa thiếu, thừa hoặc sai kiểu; sửa được thì sửa, không thì nói lại cho nó."""
    if name not in SPECS:
        raise Refused(f"there is no function {name}")
    found = {}
    for key, spec in SPECS[name].items():
        value = args.get(key)
        if value is None or not str(value).strip():
            raise Refused(f"{key} is missing, ask the customer if you do not know it")
        if spec["type"] == "integer":
            digits = str(int(value)) if isinstance(value, float) else re.sub(r"\D", "", str(value))
            if not digits:
                raise Refused(f"{key} must be a number")
            value = int(digits)
        else:
            value = str(value).strip()
        if "enum" in spec and value not in spec["enum"]:
            raise Refused(f"{key} must be one of {', '.join(spec['enum'])}")
        found[key] = value
    return found


def run(shop: Shop, chat_id: str, name: str, args: dict) -> dict:
    try:
        args = clean(name, args)  # tên lạ bị chặn ở đây, trước khi đụng tới `shop`
        return getattr(shop, name)(chat_id, **args)
    except Refused as e:
        return {"refused": e.english}
