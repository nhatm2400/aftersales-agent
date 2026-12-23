"""Hai màn hình chạy trên máy: `/` cho khách, `/desk` cho nhân viên."""

import base64
import json
from collections.abc import Callable
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .agent import answer, give_up
from .desk import Desk
from .gemini import LLM, LLMError
from .shop import AGENT, CUSTOMER, Refused, Shop, Unknown
from .texts import LANGUAGES

PAGE = Path(__file__).parent / "page"
MAX_TEXT, MAX_IMAGE = 2_000, 4_000_000  # ký tự, byte
MAX_BODY = 6_000_000  # ảnh ở dạng base64 dài hơn một phần ba
MAX_IMAGES = 3  # ảnh cũ được gửi lại cho mô hình ở mỗi lượt nên phải có chừng mực
IMAGES = {b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg", b"RIFF": "image/webp"}


class Json(JSONResponse):
    def render(self, content) -> bytes:
        return json.dumps(content, ensure_ascii=False).encode()


async def body(request: Request) -> dict:
    # Trang web khác không gửi được kiểu nội dung này sang đây, nên không bấm duyệt thay được.
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "chỉ nhận JSON")
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY:
            raise HTTPException(413, "gửi quá nhiều dữ liệu một lần")
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise HTTPException(400, "JSON hỏng") from e
    if not isinstance(data, dict):
        raise HTTPException(400, "JSON hỏng")
    return data


def picture(data: object) -> tuple[str, bytes] | None:
    """Ảnh khách gửi: nhìn vào nội dung file, không tin tên hay kiểu mà trình duyệt khai."""
    if not data:
        return None
    try:
        raw = base64.b64decode(str(data), validate=True)
    except ValueError as e:
        raise HTTPException(400, "ảnh hỏng") from e
    kind = next((kind for head, kind in IMAGES.items() if raw.startswith(head)), "")
    if not kind or len(raw) > MAX_IMAGE:
        raise HTTPException(400, "chỉ nhận ảnh PNG, JPEG hoặc WebP dưới 4 MB")
    return kind, raw


def build_app(
    shop: Shop,
    llm: LLM | None = None,
    samples: dict[str, dict[str, str]] | None = None,
    hosts: tuple[str, ...] = ("127.0.0.1", "localhost"),
) -> Starlette:
    desk, busy = Desk(shop, llm), set()

    def shown(chat_id: str) -> dict:
        chat = shop.status(chat_id)
        rows = [
            {"id": m["id"], "role": m["role"], "text": m["text"], "at": m["at"]}
            | {"image": m["image"] is not None}
            for m in shop.messages(chat_id)
        ]
        return {"status": chat["status"], "language": chat["language"], "messages": rows}

    def config(request: Request) -> Response:
        return Json({"live": llm is not None, "samples": samples or {}})

    async def start(request: Request) -> Response:
        language = (await body(request)).get("language")
        if language not in LANGUAGES:
            raise HTTPException(400, "chưa hỗ trợ ngôn ngữ này")
        return Json({"id": await run_in_threadpool(shop.start, language)})

    def chat(request: Request) -> Response:
        return Json(shown(request.path_params["chat"]))

    def respond(chat_id: str, text: str, image: tuple[str, bytes] | None) -> dict:
        shop.say(chat_id, CUSTOMER, text, image=image)
        if shop.status(chat_id)["status"] == AGENT:
            try:
                answer(shop, llm, chat_id)
            except LLMError:  # mô hình hỏng thì khách vẫn gặp được người
                give_up(shop, chat_id)
        return shown(chat_id)

    async def send(request: Request) -> Response:
        chat_id, data = request.path_params["chat"], await body(request)
        text, image = str(data.get("text") or "").strip(), picture(data.get("image"))
        if not text and not image:
            raise HTTPException(400, "tin nhắn trống")
        if len(text) > MAX_TEXT:
            raise HTTPException(400, f"tin nhắn dài quá {MAX_TEXT} ký tự")
        if llm is None and shop.status(chat_id)["status"] == AGENT:
            raise HTTPException(
                503, "bản xem thử không gọi mô hình, muốn tự nhắn thì mở bằng lệnh demo --live"
            )
        if chat_id in busy:
            raise HTTPException(409, "trợ lý đang trả lời tin trước")
        busy.add(chat_id)
        try:
            sent = [m for m in await run_in_threadpool(shop.messages, chat_id) if m["image"]]
            if image and len(sent) >= MAX_IMAGES:
                raise HTTPException(400, f"mỗi cuộc trò chuyện nhận tối đa {MAX_IMAGES} ảnh")
            return Json(await run_in_threadpool(respond, chat_id, text, image))
        finally:
            busy.discard(chat_id)

    def file_of(rows: list, number: int) -> Response:
        for m in rows:
            if m["id"] == number and m["image"]:
                headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private"}
                return Response(m["image"], media_type=m["image_type"], headers=headers)
        raise HTTPException(404, "không có ảnh này")

    def image(request: Request) -> Response:
        return file_of(shop.messages(request.path_params["chat"]), request.path_params["number"])

    # shortcut: bàn duyệt chưa có đăng nhập vì chương trình chỉ nghe ở máy này (127.0.0.1). Phải
    # thêm đăng nhập và tách khỏi trang của khách trước khi mở ra mạng.
    def cases(request: Request) -> Response:
        return Json({"live": llm is not None, "cases": desk.cases()})

    def case(request: Request) -> Response:
        return Json(desk.case(request.path_params["case"]))

    def case_image(request: Request) -> Response:
        rows = shop.messages(desk.chat_of(request.path_params["case"]))
        return file_of(rows, request.path_params["number"])

    def acting(act: Callable[[int, dict], object]) -> Callable:
        """Một việc của nhân viên trên một ca, xong thì trả lại ca đó với dữ liệu mới."""

        async def endpoint(request: Request) -> Response:
            case_id, data = request.path_params["case"], await body(request)
            await run_in_threadpool(act, case_id, data)
            return Json(await run_in_threadpool(desk.case, case_id))

        return endpoint

    def decide(case_id: int, data: dict) -> None:
        if not isinstance(data.get("approve"), bool):
            raise HTTPException(400, "thiếu quyết định")
        actor, note = (str(data.get(key, "")) for key in ("actor", "note"))
        desk.decide(case_id, data["approve"], actor, note, data.get("account"))

    def link(case_id: int, data: dict) -> None:
        desk.link(case_id, *(str(data.get(key, "")) for key in ("reference", "order", "actor")))

    def reply(case_id: int, data: dict) -> None:
        text, translate = str(data.get("text", ""))[:MAX_TEXT], data.get("translate") is not False
        desk.reply(desk.chat_of(case_id), str(data.get("actor", "")), text, translate)

    def translate(case_id: int, data: dict) -> None:
        desk.translate(desk.chat_of(case_id))

    def page(name: str) -> Callable:
        policy = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        # Ảnh khách vừa chọn được xem trước bằng địa chỉ blob: của chính trang đó.
        headers = {"Content-Security-Policy": f"{policy}; img-src 'self' blob:"}
        return lambda request: FileResponse(PAGE / name, headers=headers)

    def refused(request: Request, error: Exception) -> Response:
        return Json({"error": str(error)}, 409)

    def missing(request: Request, error: Exception) -> Response:
        return Json({"error": "không tìm thấy"}, 404)

    def failed(request: Request, error: Exception) -> Response:
        return Json({"error": error.detail}, error.status_code)

    one = "/api/desk/cases/{case:int}"
    return Starlette(
        routes=[
            Route("/", page("chat.html")),
            Route("/desk", page("desk.html")),
            Route("/api/config", config),
            Route("/api/chats", start, methods=["POST"]),
            Route("/api/chats/{chat}", chat),
            Route("/api/chats/{chat}/messages", send, methods=["POST"]),
            Route("/api/chats/{chat}/images/{number:int}", image),
            Route("/api/desk/cases", cases),
            Route(one, case),
            Route(f"{one}/images/{{number:int}}", case_image),
            Route(f"{one}/decide", acting(decide), methods=["POST"]),
            Route(f"{one}/link", acting(link), methods=["POST"]),
            Route(f"{one}/reply", acting(reply), methods=["POST"]),
            Route(f"{one}/translate", acting(translate), methods=["POST"]),
            Mount("/page", StaticFiles(directory=PAGE)),
        ],
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=list(hosts))],
        exception_handlers={Refused: refused, Unknown: missing, HTTPException: failed},
    )
