import argparse
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import uvicorn

from . import evaluate
from .gemini import Gemini, LLMError
from .generate import START, open_shop
from .shop import VN
from .web import build_app

RESULTS = evaluate.EVAL / "results"
SEED = 13


def demo(port: int, live: bool) -> None:
    """Mở cửa hàng mẫu, mỗi lần mở là dữ liệu mới: xem các cuộc trò chuyện đã ghi, hoặc tự nhắn."""
    llm = Gemini(pause=0, retries=1) if live else None
    opened = datetime.now(VN)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "shop.db"
        # Đồng hồ của cửa hàng bắt đầu từ ngày của dữ liệu mẫu, để hạn trả hàng luôn như nhau.
        shop, samples = open_shop(path, SEED, now=lambda: START + (datetime.now(VN) - opened))
        if not live:  # tự nhắn thì cần những đơn mẫu chưa ai hỏi tới
            evaluate.replay(shop, samples, evaluate.read(evaluate.EVAL / "demo.jsonl"))
            print("Đang xem các cuộc trò chuyện đã ghi. Muốn tự nhắn thì chạy lại với --live")
        print(f"Trang của khách: http://127.0.0.1:{port}")
        print(f"Bàn duyệt:       http://127.0.0.1:{port}/desk\nCtrl+C để dừng")
        app = build_app(shop, llm, samples)
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def measure(name: str, seed: int, runs: int, enforce: bool, only: str) -> None:
    llm = Gemini()
    cases = evaluate.load_cases(evaluate.EVAL / f"{name}.toml")
    kind = name if enforce else f"{name}-naive"
    for number in range(1, runs + 1):
        out = RESULTS / llm.model / f"{kind}-{seed}-{number}.jsonl"
        with tempfile.TemporaryDirectory() as folder:
            found = evaluate.run(llm, cases, out, Path(folder), seed, enforce, only)
            for row in found:
                mark = "đúng" if row["right"] else f"SAI {row['effects']}"
                print(f"{number} {row['case']} {row['lang']}: {mark}, {row['calls']} lần gọi")
        print(f"Đã lưu {out}")


def show(paths: list[Path], errors: bool) -> None:
    runs = [evaluate.read(path) for path in paths]
    print(evaluate.report(runs))
    if errors:
        print(*evaluate.mistakes([row for run in runs for row in run]), sep="\n")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # PowerShell mặc định không in được tiếng Việt
    parser = argparse.ArgumentParser(prog="aftersales")
    sub = parser.add_subparsers(dest="command", required=True)
    web = sub.add_parser("demo", help="mở cửa hàng mẫu trên máy")
    web.add_argument("--live", action="store_true", help="tự nhắn với agent (cần GEMINI_API_KEY)")
    web.add_argument("--port", type=int, default=8000)
    test = sub.add_parser("eval", help="cho agent xử lý bộ ca mẫu (cần GEMINI_API_KEY)")
    test.add_argument("name", choices=["dev", "final"])
    test.add_argument("--seed", type=int, default=SEED)
    test.add_argument("--runs", type=int, default=1, help="số lần chạy lại cả bộ")
    test.add_argument(
        "--only",
        default="",
        help="chỉ chạy ca có một trong các chữ này trong tên, cách nhau bằng dấu phẩy",
    )
    test.add_argument("--naive", action="store_true", help="bỏ phần code kiểm luật, để so sánh")
    table = sub.add_parser("report", help="in bảng kết quả từ các file đã lưu")
    table.add_argument("paths", type=Path, nargs="+")
    table.add_argument("--errors", action="store_true", help="in từng cuộc trò chuyện bị sai")
    args = parser.parse_args()
    try:
        if args.command == "demo":
            demo(args.port, args.live)
        elif args.command == "eval":
            measure(args.name, args.seed, args.runs, not args.naive, args.only)
        else:
            show(args.paths, args.errors)
    except LLMError as e:
        sys.exit(f"Lỗi: {e}\nChạy lại lệnh này để làm tiếp.")
    except (OSError, ValueError) as e:
        sys.exit(f"Lỗi: {e}")


if __name__ == "__main__":
    main()
