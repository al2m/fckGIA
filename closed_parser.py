import base64
import json
import re
from urllib.parse import urlparse
from fastapi import HTTPException
from playwright.sync_api import sync_playwright


def normalize_cookies(cookies_raw: str) -> list[dict]:
    """Convert Cookie-Editor JSON string into Playwright-compatible cookie dicts."""
    try:
        raw = json.loads(cookies_raw)
    except Exception:
        raise HTTPException(status_code=400, detail="Некорректный JSON кук")

    if not isinstance(raw, list) or not raw:
        raise HTTPException(status_code=400, detail="Некорректный JSON кук")

    pw_cookies = []
    same_site_map = {
        "lax": "Lax",
        "strict": "Strict",
    }
    for c in raw:
        if not isinstance(c, dict) or not c.get("name") or "value" not in c or not c.get("domain"):
            continue
        secure = bool(c.get("secure", False))
        cookie = {
            "name": str(c["name"]),
            "value": str(c["value"]),
            "domain": str(c["domain"]),
            "path": str(c.get("path") or "/"),
            "httpOnly": bool(c.get("httpOnly", False)),
            "secure": secure,
        }
        exp = c.get("expirationDate")
        if exp is not None and not c.get("session"):
            try:
                cookie["expires"] = float(exp)
            except (TypeError, ValueError):
                pass

        ss = c.get("sameSite")
        if isinstance(ss, str):
            ss_low = ss.lower()
            if ss_low == "no_restriction":
                if secure:
                    cookie["sameSite"] = "None"
            elif ss_low in same_site_map:
                cookie["sameSite"] = same_site_map[ss_low]

        pw_cookies.append(cookie)

    if not pw_cookies:
        raise HTTPException(status_code=400, detail="Некорректный JSON кук")

    return pw_cookies


def parse_closed_sdamgia(url: str, cookies_raw: str) -> dict:
    """Parse a closed teacher-assigned SdamGIA variant using exported browser cookies."""
    if not url.startswith("https://") or "sdamgia.ru" not in url or "id=" not in url:
        raise HTTPException(
            status_code=400,
            detail="Некорректная ссылка: нужен адрес вида https://...sdamgia.ru/test?id=...",
        )

    pw_cookies = normalize_cookies(cookies_raw)
    warnings = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=False)
            context = browser.new_context()
            context.add_cookies(pw_cookies)
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)

            page.wait_for_function(
                "() => !!document.querySelector('.prob_maindiv') || /необходимо авторизоваться/i.test(document.body.innerText || '')",
                timeout=15000,
            )

            auth_failed = page.evaluate(
                "() => /необходимо авторизоваться/i.test(document.body.innerText || '') && !document.querySelector('.prob_maindiv')"
            )
            if auth_failed:
                browser.close()
                raise HTTPException(
                    status_code=401,
                    detail="Куки не подошли или устарели — авторизация не прошла.",
                )

            subj = page.evaluate("""() => {
                const el = document.querySelector('.Header-Subject, .sgia-header, #subject_name, .new_header');
                return el ? el.innerText.trim().split('\\n')[0] : document.title;
            }""")

            tasks = page.evaluate("""() => {
                const norm = (s) => (s || '').replace(/\\u00ad/g, '').replace(/\\s+/g, ' ').trim();
                return Array.from(document.querySelectorAll('.prob_maindiv')).map((div, idx) => {
                    const a = div.querySelector('.prob_nums a[href*="problem?id="]');
                    const probText = div.querySelector('.probtext[id^="text"]');
                    let directHref = a ? a.href : '';
                    if (!directHref && probText) {
                        const textId = (probText.id || '').replace(/^text/, '');
                        if (/^\\d+$/.test(textId)) {
                            directHref = `${window.location.origin}/problem?id=${textId}`;
                        }
                    }

                    const sourceTests = [];
                    const seenSrc = new Set();
                    div.querySelectorAll('.align-left a[href*="/test?id="]').forEach((sa) => {
                        if (sourceTests.length < 2 && sa.href && !seenSrc.has(sa.href)) {
                            seenSrc.add(sa.href);
                            sourceTests.push(sa.href);
                        }
                    });

                    const box = div.closest('.prob_view') || div.parentElement?.parentElement;
                    const hasShortInput = !!(box && box.querySelector('input.test_inp[type="text"], input.test_inp:not([type])'));
                    const isPart2 = /разв[её]рнутым ответом/i.test(box ? box.innerText : '') || (!hasShortInput && !!(box && box.querySelector('textarea, [class*="sol_uploader"]')));

                    const bodyEl = div.querySelector('[id^="body"]') || div.querySelector('.pbody');
                    const bodyText = norm(bodyEl ? bodyEl.innerText : '');
                    const texEls = bodyEl ? Array.from(bodyEl.querySelectorAll('img.tex')) : [];
                    const texSrcs = texEls.map(img => (img.getAttribute('src') || '').split('/').pop()).filter(Boolean);
                    const texAlts = texEls.map(img => img.getAttribute('alt') || '').filter(Boolean);
                    const fileImgs = bodyEl
                        ? Array.from(bodyEl.querySelectorAll('img[src*="get_file?id="]')).map(img => {
                              const src = img.getAttribute('src') || '';
                              const m = src.match(/get_file\\?id=\\d+/);
                              return m ? m[0] : src;
                          }).filter(Boolean)
                        : [];

                    const num = parseInt(div.getAttribute('data-num'), 10) || (idx + 1);
                    return {
                        num,
                        part: isPart2 ? 2 : 1,
                        directHref,
                        sourceTests,
                        bodyText,
                        texSrcs,
                        texAlts,
                        fileImgs,
                    };
                });
            }""")

            if not tasks:
                browser.close()
                raise HTTPException(
                    status_code=422,
                    detail="На странице не найдены задания.",
                )

            parsed = urlparse(url)
            origin = f"{parsed.scheme}://{parsed.netloc}/"
            unauth_ctx = browser.new_context()
            unauth_page = unauth_ctx.new_page()
            unauth_page.goto(origin, wait_until="domcontentloaded", timeout=30000)

            resolved = unauth_page.evaluate("""async (tasks) => {
                const parser = new DOMParser();
                const norm = (s) => (s || '').replace(/\\u00ad/g, '').replace(/\\s+/g, ' ').trim();
                const extractNums = (s) => (s || '').match(/\\d+[a-zA-Z]?/g) || [];

                const matchesTask = (candDiv, task) => {
                    const candImgs = Array.from(candDiv.querySelectorAll('img')).map(i => i.getAttribute('src') || '');
                    if (task.texSrcs && task.texSrcs.length > 0) {
                        if (!candImgs.some(s => s.includes(task.texSrcs[0]))) return false;
                        if (task.texSrcs.length > 1) {
                            const matchedCount = task.texSrcs.filter(ts => candImgs.some(s => s.includes(ts))).length;
                            if (matchedCount < Math.min(2, task.texSrcs.length)) return false;
                        }
                    }
                    if (task.fileImgs && task.fileImgs.length > 0) {
                        for (const fi of task.fileImgs) {
                            if (!candImgs.some(s => s.includes(fi))) return false;
                        }
                    }
                    if (!task.texSrcs || task.texSrcs.length === 0) {
                        const candText = norm(candDiv.innerText).replace(/\b\d+\.\s*/g, '');
                        const cleanBody = (task.bodyText || '').replace(/\b\d+\.\s*/g, '');
                        const prefix = cleanBody.slice(0, 60);
                        if (prefix && !candText.includes(prefix)) return false;
                        for (const n of extractNums(cleanBody)) {
                            if (!candText.includes(n)) return false;
                        }
                    }
                    return true;
                };

                const results = tasks.map(t => ({ ...t, href: '', answer: '' }));

                // Stage 1: Direct directHref lookup
                await Promise.all(results.map(async (task) => {
                    if (!task.directHref) return;
                    try {
                        const r = await fetch(task.directHref);
                        const html = await r.text();
                        const doc = parser.parseFromString(html, 'text/html');
                        if (doc.querySelector('.prob_maindiv')) {
                            task.href = task.directHref;
                            if (task.part === 1) {
                                const ans = doc.querySelector('.answer');
                                task.answer = ans ? norm(ans.innerText) : '';
                            }
                        }
                    } catch (e) {}
                }));

                // Stage 2: Source tests lookup
                const unresolvedAfter1 = results.filter(t => !t.href && t.sourceTests && t.sourceTests.length > 0);
                if (unresolvedAfter1.length > 0) {
                    const uniqueTests = Array.from(new Set(unresolvedAfter1.flatMap(t => t.sourceTests)));
                    const testDocs = {};
                    await Promise.all(uniqueTests.map(async (tu) => {
                        try {
                            const r = await fetch(tu);
                            const html = await r.text();
                            testDocs[tu] = parser.parseFromString(html, 'text/html');
                        } catch (e) {}
                    }));

                    for (const task of unresolvedAfter1) {
                        for (const tu of task.sourceTests) {
                            const doc = testDocs[tu];
                            if (!doc) continue;
                            const candDivs = Array.from(doc.querySelectorAll('.prob_maindiv'));
                            const hit = candDivs.find(d => matchesTask(d, task));
                            if (hit) {
                                const a = hit.querySelector('.prob_nums a[href*="problem?id="]');
                                if (a && a.href) {
                                    task.href = a.href;
                                    break;
                                }
                            }
                        }
                    }

                    const needAnswer = results.filter(t => t.href && t.part === 1 && !t.answer);
                    await Promise.all(needAnswer.map(async (task) => {
                        try {
                            const r = await fetch(task.href);
                            const html = await r.text();
                            const doc = parser.parseFromString(html, 'text/html');
                            const ans = doc.querySelector('.answer');
                            task.answer = ans ? norm(ans.innerText) : '';
                        } catch (e) {}
                    }));
                }

                // Stage 3: Public bank /search?search=... lookup
                const unresolvedAfter2 = results.filter(t => (t.part === 1 && !t.answer) || (t.part === 2 && !t.href));
                await Promise.all(unresolvedAfter2.map(async (task) => {
                    const altStr = (task.texAlts || []).join(' ');
                    let tokens = altStr.match(/(?:\\d+[a-zA-Z]|\\d{2,})/g) || [];
                    if (!tokens.length) {
                        tokens = altStr.match(/\\d+/g) || [];
                    }
                    const cleanedBody = (task.bodyText || '').replace(/[«»?:,.()]/g, ' ').replace(/\\s+/g, ' ').trim();
                    const q1 = cleanedBody.slice(0, 65) + (tokens.length ? ' ' + tokens.slice(0, 4).join(' ') : '');
                    const queries = [q1];
                    if (tokens.length) {
                        const first4Words = cleanedBody.split(' ').slice(0, 4).join(' ');
                        const q2 = first4Words + ' ' + tokens.slice(0, 3).join(' ');
                        if (q2 !== q1) queries.push(q2);
                    }

                    for (const q of queries) {
                        let matched = false;
                        for (let pg = 1; pg <= 5; pg++) {
                            try {
                                const r = await fetch(`${window.location.origin}/search?search=${encodeURIComponent(q)}&page=${pg}`);
                                const html = await r.text();
                                const doc = parser.parseFromString(html, 'text/html');
                                const candDivs = Array.from(doc.querySelectorAll('.prob_maindiv'));
                                const hit = candDivs.find(d => matchesTask(d, task));
                                if (hit) {
                                    const a = hit.querySelector('.prob_nums a[href*="problem?id="]');
                                    if (a && a.href) task.href = a.href;
                                    if (task.part === 1) {
                                        const ans = hit.querySelector('.answer');
                                        task.answer = ans ? norm(ans.innerText) : '';
                                    }
                                    if ((task.part === 1 && task.answer) || (task.part === 2 && task.href)) {
                                        matched = true;
                                        break;
                                    }
                                }
                                if (candDivs.length < 20) break;
                            } catch (e) { break; }
                        }
                        if (matched) break;
                    }
                }));

                return results;
            }""", tasks)

            items = []
            p2_tasks = [t for t in resolved if t["part"] == 2]
            if p2_tasks:
                unauth_page.set_viewport_size({"width": 1100, "height": 900})

            for t in resolved:
                if t["part"] == 1:
                    clean_a = re.sub(r'^Ответ:\s*', '', t.get("answer") or '').strip().rstrip('.')
                    img_b64 = ""
                    if not clean_a:
                        try:
                            el = page.locator(f".prob_maindiv[data-num='{t['num']}']").first
                            if el.count() == 0:
                                el = page.locator(".prob_maindiv").nth(t["num"] - 1)
                            el.evaluate("node => Promise.all([...node.querySelectorAll('img')].map(img => img.complete ? null : new Promise(r => { img.onload = r; img.onerror = r; })))")
                            png = el.screenshot()
                            if png.startswith(b"\x89PNG"):
                                img_b64 = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
                        except Exception:
                            pass
                        if not img_b64:
                            warnings.append(f"Задание {t['num']}: не удалось достать ответ")
                    items.append({"num": t["num"], "part": 1, "answer": clean_a, "image": img_b64})
                else:
                    img_b64 = ""
                    if t.get("href"):
                        try:
                            unauth_page.goto(t["href"], wait_until="domcontentloaded", timeout=20000)
                            el = unauth_page.locator(".prob_maindiv").first
                            el.wait_for(timeout=10000)
                            el.evaluate("node => Promise.all([...node.querySelectorAll('img')].map(img => img.complete ? null : new Promise(r => { img.onload = r; img.onerror = r; })))")
                            png = el.screenshot()
                            if not png.startswith(b"\x89PNG"):
                                warnings.append(f"Задание {t['num']}: скриншот не является валидным PNG")
                            else:
                                img_b64 = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
                        except Exception:
                            warnings.append(f"Задание {t['num']}: не удалось снять скриншот")
                    else:
                        warnings.append(f"Задание {t['num']}: не удалось снять скриншот")
                    items.append({"num": t["num"], "part": 2, "image": img_b64})

            browser.close()

        items.sort(key=lambda x: x["num"])
        return {"subject": subj, "items": items, "warnings": warnings}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=502, detail="Неизвестная ошибка, связанная с сайтом")
