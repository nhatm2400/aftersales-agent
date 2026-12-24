"""Mọi thứ phụ thuộc ngôn ngữ: nhận ra tiếng của khách, cách xưng hô, câu cửa hàng tự gửi."""

import re

LANGUAGES = {"vi": "Vietnamese", "en": "English"}
STYLES = {
    "vi": "Vietnamese with full diacritics, even when the customer types without them. Call the "
    'customer "bạn" and yourself "mình"',
    "en": "English",
}

NAMES = {"vi": re.compile("vietnamese|ti[eế]ng vi[eệ]t"), "en": re.compile("english|ti[eế]ng anh")}

# Những chữ cái chỉ tiếng Việt mới có, để không nhầm với "está" hay "café".
VIETNAMESE = re.compile("[ăđơưĩũ\u1ea0-\u1ef9]")
# Chữ hay gặp trong tiếng Việt gõ không dấu và trong tiếng Anh. Không kể những chữ có ở cả hai,
# như "the", "can", "so", và những chữ người Việt cũng hay chen vào, như "order", "check", "ok".
PLAIN_VIETNAMESE = set(
    """minh mk toi tui em ban oi roi chua khong ko cho giup voi nha nhe duoc dc dau gi sao vay la
    cua bi tru tien nap tra lai mua nham hoan don sdt ck chuyen khoan nhan gui thoi muon lan ma
    nay hom qua gio ngay""".split()
)
ENGLISH = set(
    """i i'm i've my me you your it it's is are was were be this that these to of for and but not
    don't didn't can't have has had did does want need what why how when where who which still yet
    never already with from just there they their will would could should nothing paid bought got
    get give sent wrong right money back please another""".split()
)


def language_of(text: str) -> str:
    """Tiếng của một tin nhắn, hoặc chuỗi rỗng nếu tin quá ngắn hay trộn đều hai thứ tiếng."""
    words = re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)*", text.lower().replace("’", "'"))
    vi = sum(bool(VIETNAMESE.search(word)) or word in PLAIN_VIETNAMESE for word in words)
    en = sum(word in ENGLISH for word in words)
    if max(vi, en) < 2 or max(vi, en) < 2 * min(vi, en):
        return ""
    return "vi" if vi > en else "en"


def named_in(text: str) -> set[str]:
    """Những thứ tiếng được gọi tên: "answer in Vietnamese", nhưng cũng có thể là "I can't read
    Vietnamese", nên chỉ biết là khách có nhắc tới, còn khách muốn gì thì để mô hình đọc."""
    return {code for code, name in NAMES.items() if name.search(text.lower())}


NOTICES = {
    "to_staff": {
        "vi": "Mình chưa xử lý được việc này nên đã chuyển cho nhân viên. "
        "Bạn cứ để khung chat này, nhân viên sẽ trả lời ở đây.",
        "en": "I could not finish this, so I passed it to a staff member. "
        "Please keep this chat, they will answer here.",
    },
    "payment_linked": {
        "vi": "Cửa hàng đã tìm thấy khoản {amount} của đơn {order} và đã giao hàng cho bạn.",
        "en": "We found your payment of {amount} for order {order} and delivered the order.",
    },
    "refund_approved": {
        "vi": "Nhân viên đã duyệt hoàn {amount} cho đơn {order}. Tiền về lại phương thức thanh "
        "toán ban đầu trong 3 đến 5 ngày làm việc.",
        "en": "A staff member approved a refund of {amount} for order {order}. The money returns "
        "to your original payment method within 3 to 5 working days.",
    },
    "refund_rejected": {
        "vi": "Nhân viên đã xem và không duyệt yêu cầu hoàn {amount} cho đơn {order}.",
        "en": "A staff member reviewed the refund of {amount} for order {order} and declined it.",
    },
    "recovery_approved": {
        "vi": "Gói nạp của đơn {order} đã được chuyển vào tài khoản {account}.",
        "en": "The top-up of order {order} was moved to account {account}.",
    },
    "recovery_rejected": {
        "vi": "Nhân viên đã thử nhưng không chuyển được gói nạp của đơn {order} sang tài khoản "
        "{account}.",
        "en": "A staff member tried but could not move the top-up of order {order} to account "
        "{account}.",
    },
}


def money(amount: int, language: str) -> str:
    if language == "vi":
        return f"{amount:,}".replace(",", ".") + " đ"
    return f"{amount:,} VND"


def notice(key: str, language: str, amount: int = 0, **more: str) -> str:
    return NOTICES[key][language].format(amount=money(amount, language), **more)
