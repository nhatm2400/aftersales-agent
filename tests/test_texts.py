import pytest

from aftersales.evaluate import EVAL, load_cases
from aftersales.texts import language_of, named_in


@pytest.mark.parametrize(
    "text, language",
    {
        "nap goi roi ma chua vao, don OD1, sdt 0100": "vi",
        "sốp ơi mk ck r mà k thấy mã": "vi",
        "bought gems 5 hours ago, nothing arrived yet": "en",
        "I don’t have my code": "en",
        "Shop ơi mình payment success rồi mà order chưa có code": "vi",
        "Hello shop, order đã trả tiền but I still have no code, please check it": "en",
        "Hello shop, order đã trả tiền but I still have no code": "",
        "OD123456 0100549881": "",
        "¿Dónde está mi código? Pagué ayer": "",
        "ยังไม่ได้รับรหัสเลยครับ": "",
        "ok thanks": "",
        "": "",
    }.items(),
)
def test_the_language_of_one_message(text, language):
    assert language_of(text) == language


def test_languages_called_by_name():
    assert named_in("Please answer me in Vietnamese") == {"vi"}
    assert named_in("Trả lời mình bằng Tiếng Anh nhé") == {"en"} == named_in("noi tieng anh di")
    assert named_in("My Vietnamese is bad, English please") == {"vi", "en"}
    assert named_in("Đơn của anh chưa có mã") == set()


def test_every_first_message_for_tuning_is_recognised():
    for case in load_cases(EVAL / "dev.toml"):
        if case.id in ("switches_language", "asks_other_language"):
            continue
        for lang, turns in case.turns.items():
            assert language_of(turns[0]) in ("", lang), (case.id, turns[0])
