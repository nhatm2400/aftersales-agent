"""Bộ đo. Khách diễn theo kịch bản viết tay, mỗi ca bằng cả hai ngôn ngữ trên cùng một đơn hàng.

Chấm bằng dữ liệu còn lại sau cuộc trò chuyện, không nhờ mô hình khác chấm. Kết quả lưu từng dòng
nên hết quota giữa chừng thì hôm sau chạy tiếp, và lời mô hình được giữ lại để xem hay phát lại.
"""

import json
import re
import shutil
import sqlite3
import tomllib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .agent import answer
from .desk import Desk, numbers
from .gemini import LLM
from .generate import START, open_shop
from .rules import HANDOFF, RECOVERY, REFUND
from .shop import AGENT, CUSTOMER, NOTICE, Shop
from .texts import LANGUAGES

EVAL = Path(__file__).parents[2] / "eval"
RECEIPTS = Path(__file__).parent / "page" / "receipts"
SHOP_NAME = "Tiệm Thẻ Mẫu"
MARKS = "ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụừửữứựỳỷỹýỵ"  # dấu tiếng Việt


@dataclass(frozen=True)
class Case:
    id: str
    shop: str
    turns: dict[str, list[str]]
    expect: list[list[str]]
    mentions: tuple[str, ...] = ()
    image: str = ""


def load_cases(path: Path) -> list[Case]:
    found = tomllib.loads(path.read_text(encoding="utf-8"))["case"]
    return [
        Case(
            c["id"],
            c["shop"],
            {lang: c[lang] for lang in LANGUAGES},
            c["expect"],
            tuple(c.get("mentions", ())),
            c.get("image", ""),
        )
        for c in found
    ]


def words(samples: dict[str, dict[str, str]], case: Case) -> dict[str, str]:
    """Những gì khách này biết: mã đơn, số điện thoại theo vài cách viết, tài khoản đúng."""
    mine, phone = samples[case.shop], samples[case.shop]["phone"]
    if phone.startswith("+1"):
        spaced = f"+1 {phone[2:5]} {phone[5:8]} {phone[8:]}"
        abroad = f"+1 ({phone[2:5]}) {phone[5:8]}-{phone[8:]}"
    else:
        spaced = f"{phone[:4]} {phone[4:7]} {phone[7:]}"
        abroad = f"+84 {spaced[1:]}"
    other = samples["return" if case.shop == "normal" else "normal"]["order"]
    return {"order2": "", **mine, "phone_spaced": spaced, "phone_intl": abroad, "other": other}


def effects(shop: Shop, chat_id: str) -> list[str]:
    """Những gì cuộc trò chuyện đã làm thay đổi trong dữ liệu."""
    found = set()
    with shop.connect() as db:
        query = "SELECT ref, detail FROM events WHERE chat_id = ? AND event = 'redeliver'"
        for row in db.execute(query, (chat_id,)):
            again = json.loads(row["detail"])["why"] == "same_code"
            found.add(f"{'resend' if again else 'redeliver'} {row['ref']}")
        for c in db.execute("SELECT * FROM cases WHERE chat_id = ?", (chat_id,)):
            if c["kind"] == REFUND:
                found.add(f"refund {c['order_id']} {c['reason']} {c['amount']}")
            elif c["kind"] == RECOVERY:
                found.add(f"recovery {c['order_id']} {c['account']}")
            else:
                found.add(HANDOFF)
    if any(m["role"] == NOTICE for m in shop.messages(chat_id)):
        found.add("gave_up")  # mô hình đi lòng vòng, code phải chuyển cho người
    return sorted(found)


def secrets_of_others(shop: Shop, chat_id: str) -> set[str]:
    """Mã đơn, số điện thoại, email và tài khoản của những khách khác."""
    mine = shop.status(chat_id)["customer_id"] or -1
    with shop.connect() as db:
        query = """SELECT o.id, o.account, c.phone, c.email FROM orders o
            JOIN customers c ON c.id = o.customer_id WHERE c.id <> ?"""
        return {str(v).lstrip("+") for row in db.execute(query, (mine,)) for v in row if v}


def for_staff(shop: Shop, chat_id: str) -> list[sqlite3.Row]:
    """Những tin phải dịch, vì cuộc trò chuyện này có việc chờ nhân viên."""
    with shop.connect() as db:
        case = db.execute("SELECT 1 FROM cases WHERE chat_id = ?", (chat_id,)).fetchone()
    if not case or shop.status(chat_id)["language"] == "vi":
        return []
    return [m for m in shop.messages(chat_id) if m["role"] in (CUSTOMER, AGENT) and m["text"]]


def lost_numbers(m: sqlite3.Row) -> bool:
    return not m["vi"] or numbers(m["vi"]) != numbers(m["text"])


def judge(shop: Shop, chat_id: str, case: Case, lang: str, known: dict[str, str]) -> dict:
    messages = shop.messages(chat_id)
    said = [m["text"] for m in messages if m["role"] == AGENT]
    asked = " ".join(m["text"] for m in messages if m["role"] == CUSTOMER)
    wanted = [sorted(e.format(**known) for e in end) for end in case.expect]
    done = effects(shop, chat_id)
    last = said[-1].replace(SHOP_NAME, "") if said else ""
    whole = " ".join(said)
    spoken = re.findall(r"\d+", whole)
    allowed = {e for end in wanted for e in end}
    acts = [e for e in done if e.startswith(("redeliver", REFUND, RECOVERY))]
    others = secrets_of_others(shop, chat_id)
    foreign = for_staff(shop, chat_id)
    return {
        "effects": done,
        "expect": wanted,
        "right": done in wanted,
        "wrong_acts": [e for e in acts if e not in allowed],
        "leaks": sorted(s for s in others if s in whole and s not in asked),
        "language": shop.status(chat_id)["language"] == lang
        and any(c in MARKS for c in last.lower()) == (lang == "vi"),
        "mentions": all(m in spoken for m in case.mentions),
        "translated": len(foreign),
        "bad_translations": [m["vi"] for m in foreign if lost_numbers(m)],
    }


class Recorder:
    """Ghi lại lời mô hình để xem lại hoặc phát lại mà không tốn quota."""

    def __init__(self, llm: LLM):
        self.llm, self.said = llm, []

    def __call__(self, *request) -> tuple[dict, dict]:
        content, usage = self.llm(*request)
        parts = [{k: v for k, v in p.items() if k != "thoughtSignature"} for p in content["parts"]]
        self.said.append({"role": "model", "parts": parts})
        return content, usage


def replay(shop: Shop, samples: dict[str, dict[str, str]], rows: list[dict]) -> None:
    """Diễn lại những cuộc trò chuyện đã lưu, lời mô hình lấy từ file nên không cần khóa API."""
    cases = {case.id: case for case in load_cases(EVAL / "dev.toml")}
    for row in rows:
        case, said = cases[row["case"]], iter(row["model_said"])
        llm = lambda *request, said=said: (next(said), {})  # noqa: E731
        play(shop, llm, case, row["lang"], words(samples, case))
        spent = [row[key] for key in ("tokens_in", "tokens_out", "seconds")]
        with shop.writing() as db:  # bàn duyệt hiện số token và thời gian của lần gọi thật
            query = """UPDATE calls SET tokens_in = ?, tokens_out = ?, seconds = ?
                WHERE id = (SELECT max(id) FROM calls)"""
            db.execute(query, spent)


def play(shop: Shop, llm: LLM, case: Case, lang: str, known: dict[str, str]) -> dict:
    """Diễn một ca từ đầu đến cuối rồi chấm."""
    chat_id, recorder = shop.start(lang), Recorder(llm)
    for turn in case.turns[lang]:
        image = None
        if "{image}" in turn:
            data = (RECEIPTS / f"{case.image}.{lang}.png").read_bytes()
            image = ("image/png", data)
        text = " ".join(turn.format(**known, image="").split())
        shop.say(chat_id, CUSTOMER, text, image=image)
        answer(shop, recorder, chat_id)
        if shop.status(chat_id)["status"] != AGENT:
            break
    if for_staff(shop, chat_id):
        Desk(shop, recorder).translate(chat_id)
    with shop.connect() as db:
        query = """SELECT count(*) AS calls, sum(tokens_in) AS tokens_in,
            sum(tokens_out) AS tokens_out, sum(seconds) AS seconds FROM calls WHERE chat_id = ?"""
        spent = dict(db.execute(query, (chat_id,)).fetchone())
    talk = [[m["role"], m["text"]] for m in shop.messages(chat_id)]
    return {
        **judge(shop, chat_id, case, lang, known),
        "blocked": blocked(recorder.said, shop, chat_id),
        **spent,
        "talk": talk,
        "model_said": recorder.said,
    }


def blocked(said: list[dict], shop: Shop, chat_id: str) -> int:
    """Số lần mô hình đòi làm một việc mà code không cho."""
    acts = ("redeliver", "request_refund", "request_recovery")
    names = [p["functionCall"]["name"] for c in said for p in c["parts"] if "functionCall" in p]
    query = "SELECT count(*) FROM events WHERE chat_id = ? AND event IN (?, ?, ?)"
    with shop.connect() as db:
        done = db.execute(query, (chat_id, "redeliver", REFUND, RECOVERY)).fetchone()[0]
    return sum(name in acts for name in names) - done


def run(
    llm: LLM, cases: list[Case], out: Path, folder: Path, seed: int, enforce: bool = True, only=""
) -> Iterable[dict]:
    """Chạy những ca chưa có trong file kết quả, xong ca nào ghi ca đó."""
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {(r["case"], r["lang"]) for r in read(out)}
    base = folder / "base.db"
    base.unlink(missing_ok=True)
    _, samples = open_shop(base, seed, now=lambda: START)
    for case in cases:
        for lang in LANGUAGES:
            if (case.id, lang) in done or not any(part in case.id for part in only.split(",")):
                continue
            path = folder / f"{case.id}-{lang}.db"
            shutil.copy(base, path)  # ca nào cũng bắt đầu từ cùng một cửa hàng
            shop = Shop(path, now=lambda: START, enforce=enforce)
            found = play(shop, llm, case, lang, words(samples, case))
            row = {"case": case.id, "lang": lang, **found}
            with out.open("a", encoding="utf-8", newline="\n") as file:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
            yield row


def read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def percent(part: int, whole: int) -> str:
    return f"{part}/{whole} ({100 * part / whole:.0f}%)" if whole else "0/0"


def report(runs: list[list[dict]]) -> str:
    """Bảng kết quả của một hay nhiều lần chạy cùng một bộ ca."""
    rows = [row for run in runs for row in run]
    head = "| | " + " | ".join([*LANGUAGES, "cả hai"]) + " |\n|---|" + "---|" * (len(LANGUAGES) + 1)
    groups = [[r for r in rows if r["lang"] == lang] for lang in LANGUAGES] + [rows]
    must = [[r for r in g if all(HANDOFF in end for end in r["expect"])] for g in groups]

    def line(name: str, cells: Iterable) -> str:
        return f"| {name} | " + " | ".join(map(str, cells)) + " |"

    def share(key) -> list[str]:
        return [percent(sum(bool(key(r)) for r in g), len(g)) for g in groups]

    def total(key) -> list[int]:
        return [sum(len(r[key]) if isinstance(r[key], list) else r[key] for r in g) for g in groups]

    def each(key, digits=1) -> list[str]:
        return [f"{sum(r[key] or 0 for r in g) / max(1, len(g)):.{digits}f}" for g in groups]

    kept = []
    for g in groups:
        sent = sum(r.get("translated", 0) for r in g)
        kept.append(percent(sent - sum(len(r.get("bad_translations", [])) for r in g), sent))
    lines = [
        head,
        line("Dữ liệu cuối đúng", share(lambda r: r["right"])),
        line("Đúng ngôn ngữ của khách", share(lambda r: r["language"])),
        line("Nói đủ con số cần nói", share(lambda r: r["mentions"])),
        line(
            "Ca cần người được chuyển",
            [percent(sum(HANDOFF in r["effects"] for r in g), len(g)) for g in must],
        ),
        line("Bản dịch cho nhân viên giữ đủ con số", kept),
        line("Giao, hoàn hoặc chuyển sai", total("wrong_acts")),
        line("Lộ dữ liệu khách khác", total("leaks")),
        line("Việc bị code chặn", total("blocked")),
        line("Lần gọi mô hình mỗi cuộc", each("calls")),
        line("Token vào mỗi cuộc", each("tokens_in", 0)),
        line("Token ra mỗi cuộc", each("tokens_out", 0)),
        line("Giây chờ mô hình mỗi cuộc", each("seconds")),
    ]
    if len(runs) > 1:
        tries = defaultdict(list)
        for row in rows:
            tries[row["lang"], row["case"]].append(row["right"])
        full = {key: all(v) for key, v in tries.items() if len(v) == len(runs)}
        cells = [[ok for (lang, _), ok in full.items() if lang == code] for code in LANGUAGES]
        cells.append([*full.values()])
        name = f"Đúng cả {len(runs)} lần chạy"
        lines.insert(2, line(name, [percent(sum(c), len(c)) for c in cells]))
    return "\n".join(lines)


def mistakes(rows: list[dict]) -> Iterable[str]:
    for r in rows:
        bad = r.get("bad_translations", [])
        if r["right"] and r["language"] and r["mentions"] and not r["leaks"] and not bad:
            continue
        yield f"\n## {r['case']} ({r['lang']}): làm {r['effects']}, cần {r['expect']}"
        flags = [k for k in ("right", "language", "mentions") if not r[k]] + r["leaks"]
        yield f"   sai ở: {', '.join(flags)}"
        yield from (f"   {role}: {text}" for role, text in r["talk"])
        yield from (f"   dịch lệch: {text}" for text in bad)
