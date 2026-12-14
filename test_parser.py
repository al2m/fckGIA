from fastapi import HTTPException
from parser import parse_sdamgia


def test_invalid_url():
    try:
        parse_sdamgia("https://google.com")
        assert False, "Должен был упасть с 400"
    except HTTPException as e:
        assert e.status_code == 400
    print("[OK] test_invalid_url")


def test_real_variant():
    res = parse_sdamgia("https://math-oge.sdamgia.ru/test?id=83698579")
    assert res["subject"], "Пустой заголовок"
    p1 = [x for x in res["items"] if x["part"] == 1]
    p2 = [x for x in res["items"] if x["part"] == 2]
    assert len(p1) == 19, f"Ожидалось 19 заданий в Части 1, получено {len(p1)}"
    assert len(p2) == 6, f"Ожидалось 6 заданий в Части 2, получено {len(p2)}"
    assert all(x["answer"] for x in p1), "Есть пустой ответ в Части 1"
    assert all(x["image"].startswith("data:image/png;base64,") for x in p2), "Невалидный PNG в Части 2"
    print("[OK] test_real_variant")


if __name__ == "__main__":
    test_invalid_url()
    test_real_variant()
    print("Все тесты пройдены!")
