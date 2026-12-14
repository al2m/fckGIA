import base64
import re
from fastapi import HTTPException
from playwright.sync_api import sync_playwright


def parse_sdamgia(url: str) -> dict:
    if not url.startswith("https://") or "sdamgia.ru" not in url or "id=" not in url:
        raise HTTPException(
            status_code=400,
            detail="Некорректная ссылка: нужен адрес вида https://...sdamgia.ru/test?id=...",
        )

    warnings = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=False)
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector(".prob_nums a", timeout=15000)

            subj = page.evaluate("""() => {
                const el = document.querySelector('.Header-Subject, .sgia-header, #subject_name, .new_header');
                return el ? el.innerText.trim().split('\\n')[0] : document.title;
            }""")

            meta = page.evaluate("""() => {
                return Array.from(document.querySelectorAll('.prob_maindiv')).map((div, idx) => {
                    const a = div.querySelector('.prob_nums a[href*="problem?id="]');
                    const box = div.closest('.prob_view') || div.parentElement?.parentElement;
                    const isPart2 = /разв[её]рнутым ответом/i.test(box ? box.innerText : '');
                    return { num: idx + 1, href: a ? a.href : '', part: isPart2 ? 2 : 1 };
                }).filter(x => x.href);
            }""")

            if not meta:
                browser.close()
                raise HTTPException(
                    status_code=422,
                    detail="На странице не найдены задания (возможно, неверный id варианта).",
                )

            p1_meta = [m for m in meta if m["part"] == 1]
            p2_meta = [m for m in meta if m["part"] == 2]

            raw_answers = page.evaluate("""async (urls) => {
                const parser = new DOMParser();
                return await Promise.all(urls.map(async (u) => {
                    try {
                        const r = await fetch(u);
                        const html = await r.text();
                        const doc = parser.parseFromString(html, 'text/html');
                        const ans = doc.querySelector('.answer');
                        return ans ? ans.innerText.replace(/\\s+/g, ' ').trim() : '';
                    } catch (e) { return ''; }
                }));
            }""", [m["href"] for m in p1_meta])

            items = []
            for m, a in zip(p1_meta, raw_answers):
                clean_a = re.sub(r'^Ответ:\s*', '', a).strip().rstrip('.')
                if not clean_a:
                    warnings.append(f"Задание {m['num']}: не удалось достать ответ")
                items.append({"num": m["num"], "part": 1, "answer": clean_a})

            page.set_viewport_size({"width": 1100, "height": 900})
            for m in p2_meta:
                img_b64 = ""
                try:
                    page.goto(m["href"], wait_until="domcontentloaded", timeout=20000)
                    el = page.locator(".prob_maindiv").first
                    el.wait_for(timeout=10000)
                    png = el.screenshot()
                    if not png.startswith(b"\x89PNG"):
                        warnings.append(f"Задание {m['num']}: скриншот не является валидным PNG")
                    else:
                        img_b64 = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
                except Exception:
                    warnings.append(f"Задание {m['num']}: не удалось снять скриншот")
                items.append({"num": m["num"], "part": 2, "image": img_b64})

            browser.close()

        items.sort(key=lambda x: x["num"])
        return {"subject": subj, "items": items, "warnings": warnings}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=502, detail="Неизвестная ошибка, связанная с сайтом")
