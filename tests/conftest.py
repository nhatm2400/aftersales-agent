import json
import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from aftersales.generate import START, open_shop
from aftersales.shop import Shop


class Script:
    """Mô hình giả: nói lần lượt đúng những gì đã viết sẵn."""

    def __init__(self, *steps):
        self.steps, self.seen = list(steps), []

    def __call__(self, system, contents, tools):
        assert contents[-1]["role"] == "user"  # Gemini từ chối nếu lượt cuối là của mô hình
        self.seen.append((system, list(contents), tools))
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        calls = [step] if isinstance(step, tuple) else step
        parts = [
            {"functionCall": {"name": name, "args": args, "id": f"c{i}"}, "thoughtSignature": "s"}
            for i, (name, args) in enumerate(calls)
        ]
        usage = {"promptTokenCount": 10, "candidatesTokenCount": 2, "thoughtsTokenCount": 1}
        return {"role": "model", "parts": parts}, usage


def reply(text="Dạ vâng", language="vi"):
    return "reply", {"language": language, "text": text}


def with_translator(llm, change=lambda text: text):
    """Thêm phần dịch cho nhân viên vào mô hình giả. Bản dịch là câu gốc qua hàm `change`."""

    def call(system, contents, tools):
        if tools[0]["name"] != "submit":
            return llm(system, contents, tools)
        rows = json.loads(contents[0]["parts"][0]["text"])
        rows = [{"id": row["id"], "text": change(row["text"])} for row in rows]
        return Script(("submit", {"translations": rows}))(system, contents, tools)

    return call


@pytest.fixture(scope="session", autouse=True)
def quick_disk():
    """Giữ file tạm của SQLite trong bộ nhớ, vì trên Windows tạo và xóa file rất chậm."""
    connect = sqlite3.connect

    def quick(*args, **options):
        db = connect(*args, **options)
        db.executescript("PRAGMA synchronous = OFF; PRAGMA journal_mode = MEMORY;")
        return db

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sqlite3, "connect", quick)
        yield


@pytest.fixture(scope="session")
def base(tmp_path_factory):
    path = tmp_path_factory.mktemp("base") / "shop.db"
    return path, open_shop(path, 11, now=lambda: START)[1]


@pytest.fixture
def store(base, tmp_path):
    """Một cửa hàng mới tinh: `shop`, `samples`, và `enter` để vào chat bằng đơn của tình huống."""
    path, samples = base
    shutil.copy(path, tmp_path / "shop.db")
    shop = Shop(tmp_path / "shop.db", now=lambda: START)

    def enter(name, language="vi"):
        chat = shop.start(language)
        shop.verify_customer(chat, samples[name]["order"], samples[name]["phone"])
        return chat, samples[name]["order"]

    return SimpleNamespace(shop=shop, samples=samples, enter=enter)
