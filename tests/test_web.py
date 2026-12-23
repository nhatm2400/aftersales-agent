import base64

import pytest
from conftest import Script, reply
from starlette.testclient import TestClient

from aftersales import __main__ as command
from aftersales.gemini import LLMError
from aftersales.web import MAX_IMAGE, MAX_IMAGES, build_app

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n0000").decode()


def client(store, llm=None):
    return TestClient(build_app(store.shop, llm, store.samples), base_url="http://127.0.0.1")


def begin(web, language="vi"):
    return web.post("/api/chats", json={"language": language}).json()["id"]


def test_a_customer_talks_and_staff_approve(store):
    sample = store.samples["double"]
    order = {"order_id": sample["order"]}
    llm = Script(
        ("verify_customer", order | {"phone": sample["phone"]}),
        ("request_refund", order | {"reason": "duplicate_charge"}),
        reply("I sent a refund request.", "en"),
        ("submit", {"translations": [{"id": 0, "text": "Tôi bị trừ hai lần"}]}),
    )
    web = client(store, llm)
    chat = begin(web, "en")
    found = web.post(f"/api/chats/{chat}/messages", json={"text": "Charged twice"}).json()
    assert [m["text"] for m in found["messages"]] == ["Charged twice", "I sent a refund request."]

    case = web.get("/api/desk/cases").json()["cases"][0]
    assert (case["kind"], case["amount"], case["language"]) == ("refund", 249_000, "en")
    path = f"/api/desk/cases/{case['id']}"
    assert (
        web.post(f"{path}/translate", json={}).json()["messages"][0]["vi"] == "Tôi bị trừ hai lần"
    )
    done = web.post(f"{path}/decide", json={"approve": True, "actor": "Hà"})
    assert done.json()["case"]["status"] == "approved"
    again = web.post(f"{path}/decide", json={"approve": True, "actor": "Hà"})
    assert (again.status_code, again.json()["error"]) == (409, "Hà đã xử lý việc này rồi.")
    seen = web.get(f"/api/chats/{chat}").json()["messages"][-1]
    assert seen["role"] == "notice" and "249,000 VND" in seen["text"]
    assert "vi" not in seen and "Hà" not in str(seen)  # bản dịch và tên nhân viên là chuyện nội bộ


def test_when_the_model_fails_a_person_takes_over(store):
    web = client(store, Script(LLMError("đã hết quota")))
    chat = begin(web)
    found = web.post(f"/api/chats/{chat}/messages", json={"text": "alo"}).json()
    assert found["status"] == "staff" and "nhân viên" in found["messages"][-1]["text"]
    # Từ đây tin của khách chỉ chờ nhân viên, không gọi mô hình nữa.
    found = web.post(f"/api/chats/{chat}/messages", json={"text": "còn đó không"}).json()
    assert found["messages"][-1]["text"] == "còn đó không"
    case = web.get("/api/desk/cases").json()["cases"][0]["id"]
    sent = {"actor": "Hà", "text": "Chào bạn, mình là Hà."}
    web.post(f"/api/desk/cases/{case}/reply", json=sent)
    assert web.get(f"/api/chats/{chat}").json()["messages"][-1]["text"] == sent["text"]


def test_a_receipt_is_shown_to_its_owner_and_to_staff(store):
    web = client(store, Script(("hand_off", {"reason": "payment_problem"}), reply()))
    chat = begin(web)
    found = web.post(f"/api/chats/{chat}/messages", json={"text": "", "image": PNG}).json()
    number = found["messages"][0]["id"]
    image = web.get(f"/api/chats/{chat}/images/{number}")
    assert image.headers["content-type"] == "image/png"
    assert image.headers["x-content-type-options"] == "nosniff"
    case = web.get("/api/desk/cases").json()["cases"][0]["id"]
    assert web.get(f"/api/desk/cases/{case}/images/{number}").content == image.content
    assert web.get(f"/api/chats/{begin(web)}/images/{number}").status_code == 404


def test_what_a_customer_may_send(store):
    web = client(store, Script(*[reply()] * MAX_IMAGES))
    path = f"/api/chats/{begin(web)}/messages"
    big = base64.b64encode(b"\x89PNG" + b"0" * MAX_IMAGE).decode()
    script = base64.b64encode(b"<svg onload=alert(1)>").decode()
    for data in ({}, {"text": " "}, {"text": "a" * 2001}, {"image": script}, {"image": big}):
        assert web.post(path, json=data).status_code == 400, str(data)[:40]
    assert web.post(path, json={"image": "không phải base64"}).status_code == 400
    for _ in range(MAX_IMAGES):
        assert web.post(path, json={"image": PNG}).status_code == 200
    assert "tối đa" in web.post(path, json={"image": PNG}).json()["error"]
    assert web.get(path.removesuffix("/messages")).json()["messages"][-1]["role"] == "agent"


def test_a_second_message_waits_for_the_first_answer(store):
    answers = []

    def slow(*request):
        answers.append(web.post(path, json={"text": "nhanh lên"}))
        return Script(reply())(*request)

    web = client(store, slow)
    path = f"/api/chats/{begin(web)}/messages"
    assert web.post(path, json={"text": "alo"}).status_code == 200
    assert answers[0].status_code == 409


def test_other_sites_and_strangers_are_turned_away(store):
    web = client(store)
    form = web.post("/api/chats", content="language=vi", headers={"Content-Type": "text/plain"})
    assert form.status_code == 415
    assert web.get("/api/chats/đoán-bừa").status_code == 404
    assert web.get("/api/desk/cases/999").status_code == 404
    assert web.get("/", headers={"Host": "evil.example"}).status_code == 400
    assert web.post("/api/chats", json={"language": "th"}).status_code == 400
    assert (
        web.post(
            "/api/chats", content="{", headers={"Content-Type": "application/json"}
        ).status_code
        == 400
    )


@pytest.mark.parametrize("live", [False, True])
def test_the_demo_command(monkeypatch, live):
    monkeypatch.setattr(command, "Gemini", lambda **options: Script(reply()))

    def visit(app, **options):
        web = TestClient(app, base_url="http://127.0.0.1")
        waiting = [c for c in web.get("/api/desk/cases").json()["cases"] if c["status"] == "open"]
        assert bool(waiting) != live  # tự nhắn thì các đơn mẫu phải còn nguyên
        sent = web.post(f"/api/chats/{begin(web)}/messages", json={"text": "alo"})
        assert sent.status_code == (200 if live else 503)

    monkeypatch.setattr("uvicorn.run", visit)
    command.demo(8000, live)


def test_without_a_model_the_pages_still_open(store):
    web = client(store)
    assert web.get("/api/config").json()["live"] is False
    for path in ("/", "/desk"):
        page = web.get(path)
        assert "default-src 'self'" in page.headers["content-security-policy"]
        for name in ("style.css", "common.js"):
            assert web.get(f"/page/{name}").status_code == 200
    assert web.get("/page/receipts/fake.vi.png").status_code == 200
    path = f"/api/chats/{begin(web)}/messages"
    assert web.post(path, json={"text": "alo"}).status_code == 503


@pytest.mark.parametrize("data", [{"actor": "Hà"}, {"actor": "Hà", "approve": "yes"}])
def test_a_decision_must_be_clear(store, data):
    chat, order = store.enter("double")
    store.shop.request_refund(chat, order, "duplicate_charge")
    web = client(store)
    case = web.get("/api/desk/cases").json()["cases"][0]["id"]
    assert web.post(f"/api/desk/cases/{case}/decide", json=data).status_code == 400
