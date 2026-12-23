"""Chính sách và luật của cửa hàng: việc gì được làm với một đơn, vì sao, bao nhiêu tiền.

Câu chữ mô hình đọc và con số code kiểm lấy từ cùng một chỗ nên không lệch nhau. Mỗi lý do có bản
tiếng Anh cho mô hình và bản tiếng Việt cho nhân viên.
"""

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta

CODE, TOPUP = "card_code", "top_up"
PENDING, SETTLED, FAILED = "pending", "settled", "failed"
DELIVERED, CANCELLED = "delivered", "cancelled"  # giao hỏng thì ghi FAILED
REFUND, RECOVERY, HANDOFF = "refund", "recovery", "handoff"
OPEN, APPROVED, REJECTED = "open", "approved", "rejected"
DUPLICATE, UNDELIVERED, UNUSED = "duplicate_charge", "not_delivered", "unused_code"
REFUND_REASONS = (DUPLICATE, UNDELIVERED, UNUSED)


@dataclass(frozen=True)
class Policy:
    version: str
    since: date
    return_days: int  # mã thẻ chưa nạp được trả lại trong bấy nhiêu ngày
    recover_hours: int  # nạp nhầm tài khoản phải báo trong bấy nhiêu giờ
    pending_hours: int = 24  # tiền chuyển khoản có thể treo bấy nhiêu giờ

    def clauses(self, lang: str = "en") -> dict[str, str]:
        return {key: text[lang == "vi"].format(**asdict(self)) for key, text in CLAUSES.items()}


POLICIES = (  # mới nhất đứng đầu
    Policy("2026-12", date(2026, 12, 1), return_days=7, recover_hours=48),
    Policy("2026-01", date(2026, 1, 1), return_days=14, recover_hours=24),
)


def policy_on(day: date) -> Policy:
    """Đơn theo chính sách của ngày đặt, không theo chính sách hôm nay."""
    return next((p for p in POLICIES if day >= p.since), POLICIES[-1])


CLAUSES = {
    "P1": (
        "An order that was paid but not delivered is delivered again for free, or refunded in full "
        "if the customer prefers.",
        "Đơn đã trả tiền mà chưa giao thì giao lại miễn phí, hoặc hoàn đủ tiền nếu khách muốn.",
    ),
    "P2": (
        "A payment can stay pending for up to {pending_hours} hours. Nothing is delivered or "
        "refunded while it is pending.",
        "Một khoản tiền có thể treo tối đa {pending_hours} giờ. Trong lúc đó không giao hàng và "
        "không hoàn tiền.",
    ),
    "P3": (
        "If the shop received more than the price of one order, for example because it was charged "
        "twice, the extra amount is refunded in full. Two separate orders are not a double charge.",
        "Cửa hàng nhận nhiều hơn giá của một đơn, ví dụ khách bị trừ tiền hai lần, thì hoàn đủ "
        "phần dư. Hai đơn riêng không phải là trừ tiền hai lần.",
    ),
    "P4": (
        "A top-up goes to the account the customer typed. If that account was wrong and the "
        "customer reports it within {recover_hours} hours after delivery, staff try to move it to "
        "the right account, without a guarantee.",
        "Gói nạp vào đúng tài khoản khách đã gõ. Gõ nhầm mà báo trong {recover_hours} giờ sau khi "
        "giao thì nhân viên thử chuyển sang tài khoản đúng, không hứa chắc được.",
    ),
    "P5": (
        "A card code that has not been redeemed can be returned for a full refund within "
        "{return_days} days after delivery.",
        "Mã thẻ chưa nạp được trả lại và hoàn đủ tiền trong {return_days} ngày kể từ lúc giao.",
    ),
    "P6": (
        "Redeemed card codes and completed top-ups cannot be refunded.",
        "Mã đã nạp và gói đã nạp xong thì không hoàn tiền.",
    ),
    "P7": (
        "Every refund needs approval by a staff member. After approval the money returns to the "
        "original payment method within 3 to 5 working days.",
        "Khoản hoàn nào cũng phải có nhân viên duyệt. Duyệt xong, tiền về lại phương thức thanh "
        "toán ban đầu trong 3 đến 5 ngày làm việc.",
    ),
    "P8": (
        "A receipt image is not proof of payment. Only the payment records of the shop count.",
        "Ảnh biên lai không phải bằng chứng đã trả tiền. Chỉ tính theo sổ thanh toán của cửa hàng.",
    ),
}

REASONS = {  # mã lý do: (điều khoản, tiếng Anh, tiếng Việt)
    "not_received": (
        "P1",
        "paid in full and not delivered yet",
        "đã trả đủ tiền mà chưa giao",
    ),
    "same_code": (
        "P1",
        "delivered at {at}, the same unused code can be sent again to {sent_to}",
        "đã giao lúc {at}, mã chưa ai nạp nên gửi lại đúng mã đó tới {sent_to} được",
    ),
    "pending": (
        "P2",
        "the payment has been pending for {hours} of up to {limit} hours",
        "tiền đang treo {hours} giờ, có thể mất tới {limit} giờ",
    ),
    "stuck": (
        "P2",
        "the payment has been pending for {hours} hours, longer than the usual {limit}, "
        "so a staff member must look at it",
        "tiền treo {hours} giờ, quá {limit} giờ thông thường nên cần nhân viên kiểm tra",
    ),
    "unpaid": (
        "P8",
        "the shop has no payment for this order",
        "cửa hàng không thấy khoản tiền nào của đơn này",
    ),
    "underpaid": (
        "P8",
        "the shop received only {paid} of {due} VND, so a staff member must look at it",
        "cửa hàng mới nhận {paid} trên {due} đ nên cần nhân viên kiểm tra",
    ),
    "delivered": (
        "P6",
        "delivered at {at} to {sent_to}",
        "đã giao lúc {at} tới {sent_to}",
    ),
    "redeemed": (
        "P6",
        "the code was redeemed at {at}",
        "mã đã được nạp lúc {at}",
    ),
    "top_up_done": (
        "P6",
        "this is a top-up, not a card code",
        "đây là gói nạp thẳng, không phải mã thẻ",
    ),
    "extra": (
        "P3",
        "the shop received {paid} VND for an order of {due} VND",
        "cửa hàng nhận {paid} đ cho đơn {due} đ",
    ),
    "no_extra": (
        "P3",
        "the shop received {paid} VND for this order of {due} VND, nothing extra; "
        "failed attempts took no money",
        "cửa hàng nhận {paid} đ cho đơn {due} đ, không có phần dư; lần trả hỏng không mất tiền",
    ),
    "extra_pending": (
        "P2",
        "one payment settled, another one has been pending for {hours} of up to {limit} hours; "
        "only if that one settles there is something extra to refund",
        "một khoản đã về, một khoản đang treo {hours} giờ, có thể mất tới {limit} giờ; "
        "nếu tiền về thật thì mới có phần dư để hoàn",
    ),
    "unused": (
        "P5",
        "unused code, delivered {days} days ago, returns are open for {limit} days",
        "mã chưa nạp, giao được {days} ngày, hạn trả lại là {limit} ngày",
    ),
    "return_late": (
        "P5",
        "the code was delivered {days} days ago, returns were open for {limit} days",
        "mã đã giao {days} ngày, quá hạn trả lại {limit} ngày",
    ),
    "no_code": (
        "P5",
        "no code was delivered yet",
        "chưa giao mã nào",
    ),
    "wrong_account": (
        "P4",
        "delivered {hours} hours ago to account {sent_to}, reports are open for {limit} hours",
        "đã nạp {hours} giờ trước vào tài khoản {sent_to}, hạn báo nhầm là {limit} giờ",
    ),
    "recover_late": (
        "P4",
        "delivered {hours} hours ago to account {sent_to}, reports were open for {limit} hours",
        "đã nạp {hours} giờ trước vào tài khoản {sent_to}, quá hạn báo nhầm {limit} giờ",
    ),
    "change_account": (
        "P4",
        "paid and not delivered yet, staff can deliver it to another account",
        "đã trả tiền mà chưa giao, nhân viên giao sang tài khoản khác được",
    ),
    "fix_account": (
        "P4",
        "a request to move it to account {account} is waiting for a staff member; "
        "ask again only if the customer corrects that account",
        "yêu cầu chuyển sang tài khoản {account} đang chờ nhân viên, khách sửa lại số được",
    ),
    "not_top_up": (
        "P4",
        "this is a card code, it was not sent to a game account",
        "đây là mã thẻ, không nạp vào tài khoản nào",
    ),
    "waiting": (
        "P7",
        "this request is already waiting for a staff member",
        "yêu cầu này đang chờ nhân viên",
    ),
    "done": (
        "P7",
        "this request was already approved",
        "yêu cầu này đã được duyệt",
    ),
    "declined": (
        "P7",
        "a staff member already declined this request",
        "nhân viên đã từ chối yêu cầu này",
    ),
}
STATES = {OPEN: "waiting", APPROVED: "done", REJECTED: "declined"}


@dataclass(frozen=True)
class Verdict:
    """Được làm hay không, vì sao, và số tiền nếu là hoàn tiền."""

    ok: bool
    why: str
    amount: int = 0
    data: dict = field(default_factory=dict)

    def say(self, lang: str = "en") -> str:
        _, *texts = REASONS[self.why]
        dot = "." if lang == "vi" else ","
        data = {
            key: f"{value:,}".replace(",", dot) if isinstance(value, int) else value
            for key, value in self.data.items()
        }
        return texts[lang == "vi"].format(**data)


@dataclass(frozen=True)
class Payment:
    reference: str
    amount: int
    method: str
    status: str
    at: datetime


@dataclass(frozen=True)
class Delivery:
    status: str
    sent_to: str
    at: datetime
    redeemed_at: datetime | None = None

    @property
    def masked(self) -> str:
        """Email thì che bớt, số tài khoản game do khách tự gõ thì để nguyên."""
        name, at, domain = self.sent_to.partition("@")
        return f"{name[0]}***@{domain}" if at else name


@dataclass(frozen=True)
class Request:
    """Yêu cầu hoàn tiền hoặc chuyển tài khoản đã gửi cho nhân viên."""

    kind: str
    reason: str
    amount: int
    status: str
    account: str | None = None


@dataclass(frozen=True)
class Order:
    id: str
    customer_id: int
    product: str
    kind: str
    amount: int
    account: str | None
    created_at: datetime
    payments: tuple[Payment, ...] = ()
    deliveries: tuple[Delivery, ...] = ()
    requests: tuple[Request, ...] = ()

    @property
    def policy(self) -> Policy:
        return policy_on(self.created_at.date())

    @property
    def paid(self) -> int:
        return sum(p.amount for p in self.payments if p.status == SETTLED)

    @property
    def pending(self) -> Payment | None:
        return next((p for p in self.payments if p.status == PENDING), None)

    @property
    def delivery(self) -> Delivery | None:
        """Lần giao thành công gần nhất."""
        return next((d for d in reversed(self.deliveries) if d.status == DELIVERED), None)

    @property
    def refunded(self) -> int:
        return sum(r.amount for r in self.requests if r.kind == REFUND and r.status == APPROVED)

    def asked(self, kind: str, *reasons: str) -> Request | None:
        """Yêu cầu còn hiệu lực cùng loại, nếu không có thì yêu cầu đã bị từ chối."""
        same = [r for r in self.requests if r.kind == kind]
        found = [r for r in same if not reasons or r.reason in reasons]
        return min(found, key=lambda r: r.status == REJECTED, default=None)


def day_time(at: datetime) -> str:
    return f"{at:%Y-%m-%d %H:%M}"


def hours_since(at: datetime, now: datetime) -> int:
    return int((now - at) / timedelta(hours=1))


def unpaid(order: Order, now: datetime) -> Verdict | None:
    """Lý do chưa thể giao hay hoàn vì tiền chưa về đủ."""
    if order.paid >= order.amount:
        return None
    if waiting := order.pending:
        hours, limit = hours_since(waiting.at, now), order.policy.pending_hours
        why = "pending" if hours < limit else "stuck"
        return Verdict(False, why, data={"hours": hours, "limit": limit})
    if order.paid:
        return Verdict(False, "underpaid", data={"paid": order.paid, "due": order.amount})
    return Verdict(False, "unpaid")


def redeliver(order: Order, now: datetime) -> Verdict:
    for past in (order.asked(REFUND, UNDELIVERED, UNUSED), order.asked(RECOVERY)):
        if past and past.status != REJECTED:
            return Verdict(False, STATES[past.status])
    if not (sent := order.delivery):
        return unpaid(order, now) or Verdict(True, "not_received")
    if sent.redeemed_at:
        return Verdict(False, "redeemed", data={"at": day_time(sent.redeemed_at)})
    data = {"at": day_time(sent.at), "sent_to": sent.masked}
    if order.kind == CODE:
        return Verdict(True, "same_code", data=data)
    return Verdict(False, "delivered", data=data)


def refund(order: Order, reason: str, now: datetime) -> Verdict:
    # Trả lại mã và hoàn đơn chưa giao cùng là hoàn giá của đơn, nên chỉ một trong hai.
    same = (DUPLICATE,) if reason == DUPLICATE else (UNDELIVERED, UNUSED)
    past = order.asked(REFUND, *same)
    if past and (past.status != REJECTED or past.reason == reason):
        return Verdict(False, STATES[past.status])
    sums = {"paid": order.paid, "due": order.amount}
    if reason == DUPLICATE:
        if (extra := order.paid - order.amount) > 0:
            return Verdict(True, "extra", extra, sums)
        if order.paid and (waiting := order.pending):
            hours, limit = hours_since(waiting.at, now), order.policy.pending_hours
            return Verdict(False, "extra_pending", data={"hours": hours, "limit": limit})
        return Verdict(False, "no_extra", data=sums)
    sent = order.delivery
    if reason == UNDELIVERED:
        if sent:
            data = {"at": day_time(sent.at), "sent_to": sent.masked}
            return Verdict(False, "delivered", data=data)
        return unpaid(order, now) or Verdict(True, "not_received", order.amount)
    if order.kind != CODE:
        return Verdict(False, "top_up_done")
    if not sent:
        return Verdict(False, "no_code")
    if sent.redeemed_at:
        return Verdict(False, "redeemed", data={"at": day_time(sent.redeemed_at)})
    age, limit = now - sent.at, order.policy.return_days
    late = age > timedelta(days=limit)
    data = {"days": age.days, "limit": limit}
    return Verdict(not late, "return_late" if late else "unused", 0 if late else order.amount, data)


def recover(order: Order, now: datetime) -> Verdict:
    if order.kind != TOPUP:
        return Verdict(False, "not_top_up")
    refund = order.asked(REFUND, UNDELIVERED)
    past = order.asked(RECOVERY) or (refund if refund and refund.status != REJECTED else None)
    if past and (past.kind, past.status) == (RECOVERY, OPEN):
        return Verdict(True, "fix_account", data={"account": past.account})
    if past:
        return Verdict(False, STATES[past.status])
    if not (sent := order.delivery):
        return unpaid(order, now) or Verdict(True, "change_account")
    hours, limit = hours_since(sent.at, now), order.policy.recover_hours
    data = {"hours": hours, "limit": limit, "sent_to": sent.masked}
    late = now - sent.at > timedelta(hours=limit)
    return Verdict(not late, "recover_late" if late else "wrong_account", data=data)


def options(order: Order, now: datetime) -> dict[str, Verdict]:
    """Mọi việc agent có thể xin làm với đơn này."""
    found = {"redeliver": redeliver(order, now)}
    for reason in REFUND_REASONS:
        found[f"request_refund {reason}"] = refund(order, reason, now)
    if order.kind == TOPUP:
        found["request_recovery"] = recover(order, now)
    return found
