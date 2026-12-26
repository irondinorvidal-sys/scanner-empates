import streamlit as st
import asyncio
import sys
import re
from datetime import datetime, timedelta
from playwright.async_api import async_playwright
import pandas as pd

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

st.set_page_config(page_title="Scanner Empates v3", page_icon="⚽", layout="wide")

TERMOS_BLOQUEADOS = [
    "AMIGÁV", "AMIGAV", "FRIENDL", "AMISTOS",
    "SUB-21", "SUB-20", "SUB-19", "SUB-18", "SUB-17",
    "U21", "U20", "U19", "U18", "U17", "RESERVAS", "FEMININ", "WOMEN"
]

def fracao_para_decimal(valor_str):
    try:
        if "/" in str(valor_str):
            num, den = str(valor_str).split("/")
            return round((float(num) / float(den)) + 1.0, 2)
        return round(float(valor_str), 2)
    except Exception:
        return None

def extrair_dados_linha_flashscore(texto):
    partes = [p.strip() for p in texto.split("\n") if p.strip()]
    if len(partes) < 6 or ":" not in partes[0] or len(partes[0]) > 5:
        return None
    odds = list()
    for item in partes[3:]:
        try:
            val = float(item.replace(",", "."))
            if 1.01 <= val <= 50.0:
                odds.append(val)
        except ValueError:
            continue
    return (partes[0], partes[1], partes[2], odds[-3], odds[-2], odds[-1]) if len(odds) >= 3 else None

def analisar_lista_placares(lista_placares):
    golos, empates, validos, seca_atual = 0, 0, 0, 0
    encontrou_empate = False
    for p in lista_placares:
        nums = [int(s) for s in p.replace("\n", " ").replace("-", " ").split() if s.isdigit()]
        if len(nums) >= 2:
            golos += (nums[0] + nums[1])
            if nums[0] == nums[1]:
                empates += 1
                encontrou_empate = True
            elif not encontrou_empate:
                seca_atual += 1
            validos += 1
    return golos, empates, validos, seca_atual
async def analisar_detalhes_jogo_flashscore(page, url, cfg):
    u25_val = "N/D"
    try:
        url_base = url.split("#")[0]
        await page.goto(url_base, timeout=25000, wait_until="domcontentloaded")
        await page.wait_for_timeout(1500)

        if cfg["usar_under25"]:
            try:
                aba_odds = page.locator("a:has-text('Odds'), button:has-text('Odds')").first
                if await aba_odds.is_visible(timeout=2000):
                    await aba_odds.click()
                    await page.wait_for_timeout(1200)
                    aba_ou = page.locator("a:has-text('Mais/Menos'), a:has-text('Over/Under'), button:has-text('Mais/Menos')").first
                    if await aba_ou.is_visible(timeout=2000):
                        await aba_ou.click()
                        await page.wait_for_timeout(1200)
                    linhas = [l.strip() for l in (await page.inner_text("body")).split("\n") if l.strip()]
                    for idx, l in enumerate(linhas):
                        if l == "2.5":
                            odds_u = [float(x.replace(",", ".")) for x in linhas[idx+1:idx+8] if re.match(r"^\d+[.,]\d{2}$", x)]
                            if len(odds_u) >= 2:
                                u25_val = str(round(odds_u[1], 2))
                                break
            except Exception:
                pass

            if u25_val == "N/D" or float(u25_val) > cfg["under25_max"]:
                return False, u25_val, "N/D", "N/D", "N/D", 0

        if not cfg["usar_h2h"]:
            estrelas = 2 if (u25_val != "N/D" and float(u25_val) <= 1.65) else 1
            return True, u25_val, "Off", "Off", "Off", estrelas

        aba_h2h = page.locator("a:has-text('H2H'), button:has-text('H2H')").first
        if await aba_h2h.is_visible(timeout=2500):
            await aba_h2h.click()
            await page.wait_for_timeout(1800)

        placares = await page.eval_on_selector_all(
            "[class*='h2h__result'], [class*='h2h'] [class*='result']",
            "els => els.slice(0, 13).map(e => e.innerText.trim())"
        )
        if len(placares) < 4:
            return False, u25_val, "S/ Dados", "S/ Dados", "S/ Dados", 0

        g_c, e_c, v_c, seca_c = analisar_lista_placares(placares[:5])
        g_f, e_f, v_f, seca_f = analisar_lista_placares(placares[5:10])
        _, e_dir, _, _ = analisar_lista_placares(placares[10:13])

        total_v = v_c + v_f
        if total_v == 0:
            return False, u25_val, "S/ Dados", "S/ Dados", "S/ Dados", 0

        media = round((g_c + g_f) / total_v, 2)
        if media > cfg["media_max"]:
            return False, u25_val, media, f"{e_c}/{v_c}", f"{e_f}/{v_f}", 0

        c_ok = (e_c >= cfg["valor_empate"]) if cfg["estrategia_empate"] == "Empates Recentes" else (seca_c >= cfg["valor_empate"])
        f_ok = (e_f >= cfg["valor_empate"] if v_f > 0 else True) if cfg["estrategia_empate"] == "Empates Recentes" else (seca_f >= cfg["valor_empate"] if v_f > 0 else True)
        cond_ok = (c_ok and f_ok) if (v_f > 0 and cfg["modo_equipas"] == "Ambas as equipas (Casa E Fora)") else (c_ok or f_ok)

        if not cond_ok:
            return False, u25_val, media, f"{e_c}/{v_c} (Seca:{seca_c})", f"{e_f}/{v_f} (Seca:{seca_f})", 0

        estrelas = 1 + (1 if e_dir >= 1 else 0) + (1 if (media <= 2.10 or max(seca_c, seca_f) >= 4) else 0)
        if u25_val != "N/D" and float(u25_val) <= 1.65:
            estrelas += 1

        return True, u25_val, media, f"{e_c}/{v_c} | Seca:{seca_c}", (f"{e_f}/{v_f} | Seca:{seca_f}" if v_f > 0 else "S/ Dados"), min(estrelas, 3)
    except Exception:
        return False, u25_val, "S/ Dados", "S/ Dados", "S/ Dados", 0
async def varrer_sofascore(browser, cfg, data_str, agora, logs):
    import os
    from playwright.async_api import async_playwright

    pasta_perfil = os.path.join(os.getcwd(), "perfil_sofascore")
    jogos_encontrados = list()
    dados_ev, dados_odd = None, None

    async with async_playwright() as p_sofa:
            context = await p_sofa.chromium.launch_persistent_context(
            user_data_dir=pasta_perfil,
            executable_path="/usr/bin/chromium",
            headless=True,
            viewport={"width": 1366, "height": 900},
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled"]
        )


        page = context.pages[0] if context.pages else await context.new_page()

        async def capturar_respostas(response):
            nonlocal dados_ev, dados_odd
            try:
                url_r = response.url
                if "scheduled-events/" in url_r and response.status == 200:
                    dados_ev = await response.json()
                elif "odds/1/" in url_r and response.status == 200:
                    dados_odd = await response.json()
            except Exception:
                pass

        page.on("response", capturar_respostas)

        try:
            dominio_sofa = "https://" + "www." + "sofascore" + ".com"
            await page.goto(f"{dominio_sofa}/football", timeout=45000, wait_until="domcontentloaded")
            await page.wait_for_timeout(3500)

            if "captcha" in page.url.lower():
                logs.append("⚠️ Sofascore pediu CAPTCHA: clica na janela do navegador na barra de tarefas para confirmar (tens 25s).")
                for _ in range(25):
                    await page.wait_for_timeout(1000)
                    if "captcha" not in page.url.lower():
                        break
                await page.wait_for_timeout(3000)

            try:
                btn_cookie = page.locator("button:has-text('Consent'), button:has-text('Accept'), button:has-text('Agree'), button:has-text('Consentir'), button:has-text('Aceitar')").first
                if await btn_cookie.is_visible(timeout=2000):
                    await btn_cookie.click()
                    await page.wait_for_timeout(1500)
            except Exception:
                pass

            if cfg["amanha"]:
                dados_ev = None
                dados_odd = None
                dia_amanha = str((datetime.now() + timedelta(days=1)).day)
                try:
                    clicou_dia = await page.evaluate(f"""() => {{
                        const btns = Array.from(document.querySelectorAll('button'));
                        const alvo = btns.find(b => b.innerText.trim() === '{dia_amanha}');
                        if (alvo) {{ alvo.click(); return true; }}
                        return false;
                    }}""")
                    if clicou_dia:
                        await page.wait_for_timeout(4000)
                except Exception:
                    pass

            if not dados_odd:
                ja_tem_odds = await page.evaluate(r"""() => {
                    const txt = document.body.innerText;
                    const matches = txt.match(/\b\d+[.,]\d{2}\b/g);
                    return matches && matches.length >= 10;
                }""")
                if not ja_tem_odds:
                    await page.evaluate("""() => {
                        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                        let node;
                        while (node = walker.nextNode()) {
                            const txt = node.nodeValue.trim().toLowerCase();
                            if (txt === 'show odds' || txt === 'odds' || txt === 'probabilidades') {
                                const el = node.parentElement;
                                if (el) {
                                    el.click();
                                    if (el.parentElement) el.parentElement.click();
                                    const inp = el.parentElement ? el.parentElement.querySelector('input') : null;
                                    if (inp) inp.click();
                                    break;
                                }
                            }
                        }
                    }""")
                    await page.wait_for_timeout(6000)
            if dados_ev and dados_odd:
                mapa_odds = dados_odd.get("odds", {})
                for ev in dados_ev.get("events", []):
                    ev_id = str(ev.get("id", ""))
                    if ev_id not in mapa_odds:
                        continue

                    torneio = ev.get("tournament", {})
                    pais_liga = f"{torneio.get('category', {}).get('name', '')} - {torneio.get('name', '')}"
                    if any(t in pais_liga.upper() for t in TERMOS_BLOQUEADOS):
                        continue

                    dt_jogo = datetime.fromtimestamp(ev.get("startTimestamp", 0))
                    if (not cfg["amanha"] and dt_jogo <= agora) or dt_jogo.strftime("%Y-%m-%d") != data_str:
                        continue

                    o1 = ox = o2 = None
                    for ch in mapa_odds[ev_id].get("choices", []):
                        val_dec = fracao_para_decimal(ch.get("fractionalValue"))
                        if ch.get("name") == "1":
                            o1 = val_dec
                        elif ch.get("name") == "X":
                            ox = val_dec
                        elif ch.get("name") == "2":
                            o2 = val_dec

                    if not (o1 and ox and o2):
                        continue

                    if not (cfg["odd1_min"] <= o1 <= cfg["odd1_max"] and ox >= cfg["oddx_min"] and cfg["odd2_min"] <= o2 <= cfg["odd2_max"]):
                        continue

                    casa = ev.get("homeTeam", {}).get("name", "")
                    fora = ev.get("awayTeam", {}).get("name", "")
                    jogos_encontrados.append({
                        "match_id": f"sofa_{ev_id}", "fonte": "Sofascore", "dt": dt_jogo,
                        "hora": dt_jogo.strftime("%H:%M"), "liga": pais_liga, "casa": casa, "fora": fora,
                        "o1": o1, "ox": ox, "o2": o2, "under25": "N/D", "media": "Via Sofa",
                        "info_casa": "Via Sofa", "info_fora": "Via Sofa", "estrelas": "⭐⭐",
                        "url": f"{dominio_sofa}/football/match/{ev.get('slug', 'game')}/{ev.get('customId', '')}"
                    })
                return jogos_encontrados

            for _ in range(10):
                await page.evaluate("window.scrollBy(0, 900)")
                await page.wait_for_timeout(350)

            dados_dom = await page.evaluate("""() => {
                const resultados = [];
                const links = Array.from(document.querySelectorAll("a[href*='/match/'], a[href*='/jogo/']"));
                for (const a of links) {
                    const textoJogo = a.innerText || "";
                    let liga = "";
                    let pai = a.parentElement;
                    for (let i = 0; i < 6 && pai; i++) {
                        const prev = pai.previousElementSibling;
                        if (prev && prev.innerText) {
                            const linhasPrev = prev.innerText.split("\\n").map(s => s.trim()).filter(Boolean);
                            if (linhasPrev.length >= 1 && linhasPrev.length <= 4 && !linhasPrev[0].includes(":")) {
                                liga = linhasPrev.slice(0, 2).join(" - ");
                                break;
                            }
                        }
                        pai = pai.parentElement;
                    }
                    resultados.push({
                        href: a.getAttribute("href") || "",
                        texto: textoJogo,
                        liga: liga
                    });
                }
                return resultados;
            }""")

            vistos_sofa = set()
            com_odds = 0
            ignorar_cab = {"-", "1", "X", "2", "FT", "HT", "Live", "Show odds", "Odds", "All", "Favorites"}

            for item in dados_dom:
                linhas = [l.strip() for l in item["texto"].split("\n") if l.strip()]
                m_hora = next((l for l in linhas if re.match(r"^\d{2}:\d{2}$", l)), None)
                if not m_hora:
                    continue
                odds = [float(x.replace(",", ".")) for x in linhas if re.match(r"^\d+[.,]\d{2}$", x) and 1.01 <= float(x.replace(",", ".")) <= 50.0]
                equipas = [x for x in linhas if not re.match(r"^\d{2}:\d{2}$", x) and not re.match(r"^\d+[.,]\d{2}$", x) and len(x) > 2 and x not in ignorar_cab]
                if len(equipas) < 2:
                    continue
                chave_ev = f"{m_hora}_{equipas[0]}"
                if chave_ev in vistos_sofa:
                    continue
                vistos_sofa.add(chave_ev)
                if len(odds) < 3:
                    continue
                com_odds += 1
                o1, ox, o2 = odds[-3], odds[-2], odds[-1]
                if not (cfg["odd1_min"] <= o1 <= cfg["odd1_max"] and ox >= cfg["oddx_min"] and cfg["odd2_min"] <= o2 <= cfg["odd2_max"]):
                    continue

                liga_detectada = item["liga"].strip() if item["liga"].strip() else "Via Sofascore"
                casa, fora = equipas[0], equipas[1]
                if any(t in f"{liga_detectada} {casa} {fora}".upper() for t in TERMOS_BLOQUEADOS):
                    continue
                try:
                    dt_jogo = datetime.strptime(f"{data_str} {m_hora}", "%Y-%m-%d %H:%M")
                    if not cfg["amanha"] and dt_jogo <= agora:
                        continue
                except ValueError:
                    continue
                href = item["href"]
                jogos_encontrados.append({
                    "match_id": f"sofa_{len(vistos_sofa)}", "fonte": "Sofascore", "dt": dt_jogo,
                    "hora": m_hora, "liga": liga_detectada, "casa": casa, "fora": fora,
                    "o1": o1, "ox": ox, "o2": o2, "under25": "N/D", "media": "Via Sofa",
                    "info_casa": "Via Sofa", "info_fora": "Via Sofa", "estrelas": "⭐⭐",
                    "url": (dominio_sofa + href) if href.startswith("/") else f"{dominio_sofa}/football"
                })

            if not jogos_encontrados:
                logs.append(f"⚠️ Sofascore ({page.url.split('?')[0]}): {len(vistos_sofa)} jogos lidos | {com_odds} com odds visíveis.")

        except Exception as e:
            logs.append(f"❌ Erro Sofascore: {str(e)[:120]}")
        finally:
            await context.close()

    return jogos_encontrados
async def varrer_flashscore_desktop(browser, cfg, data_str, agora, logs):
    dominio_fs = "https://" + "www." + "flashscore" + ".pt"
    context = await browser.new_context(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        viewport={"width": 1366, "height": 900}
    )
    page = await context.new_page()
    jogos_encontrados = list()
    try:
        await page.goto(dominio_fs, timeout=60000, wait_until="domcontentloaded")
        await page.wait_for_timeout(3500)
        try:
            await page.locator("#onetrust-accept-btn-handler").click(timeout=2500)
        except Exception:
            pass
        if cfg["amanha"]:
            try:
                await page.locator("[data-testid='wcl-button-next'], button[aria-label*='Próximo'], button[class*='tomorrow']").first.click(timeout=4000)
                await page.wait_for_timeout(3000)
            except Exception:
                logs.append("⚠️ Desktop: Não foi possível mudar para amanhã.")
        for sel in ["div.filters__tab:has-text('Odds')", "button:has-text('Odds')", "text=/^Odds$/i"]:
            try:
                aba = page.locator(sel).first
                if await aba.is_visible(timeout=2000):
                    await aba.click(force=True)
                    await page.wait_for_timeout(3000)
                    break
            except Exception:
                continue
        for _ in range(15):
            await page.evaluate("window.scrollBy(0, 1200)")
            await page.wait_for_timeout(250)

        elementos = await page.query_selector_all(".sportName.soccer > div, [class*='event__header'], [id^='g_1_']")
        candidatos, ids_vistos, pais_liga = list(), set(), "Desconhecida"
        for el in elementos:
            el_id = await el.get_attribute("id") or ""
            classe = await el.get_attribute("class") or ""
            texto = (await el.inner_text()).strip()
            if not texto:
                continue
            if "event__header" in classe or not el_id.startswith("g_1_"):
                linhas_cab = [l.strip() for l in texto.split("\n") if l.strip()]
                if len(linhas_cab) >= 2 and ":" not in linhas_cab[0]:
                    pais_liga = f"{linhas_cab[1].rstrip(':')} - {linhas_cab[0]}"
                continue
            if el_id in ids_vistos or any(t in pais_liga.upper() for t in TERMOS_BLOQUEADOS):
                continue
            ids_vistos.add(el_id)
            dados = extrair_dados_linha_flashscore(texto)
            if not dados:
                continue
            hora, casa, fora, o1, ox, o2 = dados
            if not (cfg["odd1_min"] <= o1 <= cfg["odd1_max"] and ox >= cfg["oddx_min"] and cfg["odd2_min"] <= o2 <= cfg["odd2_max"]):
                continue
            try:
                dt_jogo = datetime.strptime(f"{data_str} {hora}", "%Y-%m-%d %H:%M")
                if not cfg["amanha"] and dt_jogo <= agora:
                    continue
            except ValueError:
                continue
            match_id = el_id.replace("g_1_", "")
            candidatos.append({
                "match_id": match_id, "fonte": "Flashscore Web", "dt": dt_jogo, "hora": hora,
                "liga": pais_liga, "casa": casa, "fora": fora, "o1": o1, "ox": ox, "o2": o2,
                "url": f"{dominio_fs}/jogo/{match_id}/"
            })
        for c in candidatos:
            ok, u25_str, media, info_c, info_f, estrelas = await analisar_detalhes_jogo_flashscore(page, c["url"], cfg)
            if ok:
                c.update({"under25": u25_str, "media": media, "info_casa": info_c, "info_fora": info_f, "estrelas": "⭐" * estrelas})
                jogos_encontrados.append(c)
    except Exception as e:
        logs.append(f"❌ Erro Flashscore Web: {str(e)[:120]}")
    finally:
        await context.close()
    return jogos_encontrados

async def varrer_flashscore_mobile(browser, cfg, data_str, agora, logs):
    dominio_mob = "https://" + "m." + "flashscore" + ".pt"
    dominio_fs = "https://" + "www." + "flashscore" + ".pt"
    context = await browser.new_context(
        user_agent="Mozilla/5.0 (Linux; Android 13; SM-G991B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
        viewport={"width": 412, "height": 915}
    )
    page = await context.new_page()
    jogos_encontrados = list()
    try:
        url_mob = f"{dominio_mob}/?d=1&s=5" if cfg["amanha"] else f"{dominio_mob}/?s=5"
        await page.goto(url_mob, timeout=45000, wait_until="domcontentloaded")
        await page.wait_for_timeout(2500)
        linhas_html = await page.eval_on_selector_all(
            "a[href*='/jogo/']",
            "els => els.map(a => ({ href: a.getAttribute('href') || '', texto: a.parentElement ? a.parentElement.innerText : a.innerText }))"
        )
        candidatos, ids_vistos = list(), set()
        for item in linhas_html:
            m_id = re.search(r"/jogo/([a-zA-Z0-9]+)", item["href"])
            if not m_id or m_id.group(1) in ids_vistos:
                continue
            match_id = m_id.group(1)
            ids_vistos.add(match_id)
            texto = item["texto"].strip()
            m_hora = re.search(r"\b(\d{2}:\d{2})\b", texto)
            if not m_hora:
                continue
            hora = m_hora.group(1)
            odds = [float(x.replace(",", ".")) for x in re.findall(r"\b\d+[.,]\d{2}\b", texto) if 1.01 <= float(x.replace(",", ".")) <= 50.0]
            if len(odds) < 3:
                continue
            o1, ox, o2 = odds[-3], odds[-2], odds[-1]
            if not (cfg["odd1_min"] <= o1 <= cfg["odd1_max"] and ox >= cfg["oddx_min"] and cfg["odd2_min"] <= o2 <= cfg["odd2_max"]):
                continue
            partes_eq = [p.strip() for p in re.split(r"\n|-", texto) if p.strip() and ":" not in p and not re.match(r"^\d+[.,]\d+$", p.strip())]
            if len(partes_eq) < 2:
                continue
            casa, fora = partes_eq[0], partes_eq[1]
            if any(t in f"{casa} {fora}".upper() for t in TERMOS_BLOQUEADOS):
                continue
            try:
                dt_jogo = datetime.strptime(f"{data_str} {hora}", "%Y-%m-%d %H:%M")
                if not cfg["amanha"] and dt_jogo <= agora:
                    continue
            except ValueError:
                continue
            candidatos.append({
                "match_id": match_id, "fonte": "Flashscore Mobile", "dt": dt_jogo, "hora": hora,
                "liga": "Via Mobile (Ver Link)", "casa": casa, "fora": fora, "o1": o1, "ox": ox, "o2": o2,
                "url": f"{dominio_fs}/jogo/{match_id}/"
            })
        for c in candidatos:
            ok, u25_str, media, info_c, info_f, estrelas = await analisar_detalhes_jogo_flashscore(page, c["url"], cfg)
            if ok:
                c.update({"under25": u25_str, "media": media, "info_casa": info_c, "info_fora": info_f, "estrelas": "⭐" * estrelas})
                jogos_encontrados.append(c)
    except Exception as e:
        logs.append(f"❌ Erro Flashscore Mobile: {str(e)[:120]}")
    finally:
        await context.close()
    return jogos_encontrados
async def executar_varredura_v3(cfg):
    data_str = (datetime.now() + timedelta(days=1 if cfg["amanha"] else 0)).strftime("%Y-%m-%d")
    agora = datetime.now()
    todos_candidatos, logs = list(), list()
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path="/usr/bin/chromium", headless=True, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled"])
        try:
            if cfg["fonte"] in ["Flashscore Web (Desktop)", "Todos (Flashscore + Sofascore)"]:
                todos_candidatos.extend(await varrer_flashscore_desktop(browser, cfg, data_str, agora, logs))
            if cfg["fonte"] in ["Flashscore Mobile (Rápido)", "Todos (Flashscore + Sofascore)"]:
                todos_candidatos.extend(await varrer_flashscore_mobile(browser, cfg, data_str, agora, logs))
            if cfg["fonte"] in ["Sofascore (API Rápida)", "Todos (Flashscore + Sofascore)"]:
                todos_candidatos.extend(await varrer_sofascore(browser, cfg, data_str, agora, logs))
        finally:
            await browser.close()
    unicos, vistos = list(), set()
    for j in todos_candidatos:
        chave = f"{j['hora']}_{j['casa'][:5].lower()}"
        if chave not in vistos:
            vistos.add(chave)
            unicos.append(j)
    unicos.sort(key=lambda x: x["dt"])
    aprovados, ultimo_dt = list(), None
    for j in unicos:
        if ultimo_dt is None or (j["dt"] - ultimo_dt) >= timedelta(minutes=cfg["intervalo_min"]):
            aprovados.append(j)
            ultimo_dt = j["dt"]
            if len(aprovados) >= cfg["max_jogos"]:
                break
    return aprovados, logs

st.title("⚽ Scanner de Empates v3 — Multi-Fonte & Filtros Avançados")

if "df_resultados_v3" not in st.session_state:
    st.session_state.df_resultados_v3 = None
if "logs_v3" not in st.session_state:
    st.session_state.logs_v3 = list()

with st.sidebar:
    st.header("📡 Canal de Pesquisa")
    fonte = st.radio(
        "Fonte de Jogos:",
        ["Flashscore Web (Desktop)", "Flashscore Mobile (Rápido)", "Sofascore (API Rápida)", "Todos (Flashscore + Sofascore)"],
        index=3
    )
    dia_opcao = st.radio("Dia da Varredura:", ["Hoje", "Amanhã"], index=1)
    intervalo_min = st.number_input("Intervalo mínimo entre jogos (min)", min_value=30, max_value=360, value=120, step=15)
    max_jogos = st.number_input("Máximo de Jogos na Grade", min_value=1, max_value=25, value=10)

    st.subheader("⚖️ Filtro de Odds (1X2 & Golos)")
    c1, c2 = st.columns(2)
    odd1_min = c1.number_input("Casa Mín", value=2.05, step=0.05)
    odd1_max = c2.number_input("Casa Máx", value=2.65, step=0.05)
    oddx_min = st.number_input("Empate (X) Mínimo", value=3.05, step=0.05)
    c3, c4 = st.columns(2)
    odd2_min = c3.number_input("Fora Mín", value=2.45, step=0.05)
    odd2_max = c4.number_input("Fora Máx", value=3.20, step=0.05)

    usar_under25 = st.checkbox("Filtrar Under 2.5 Golos", value=False)
    under25_max = st.number_input("Odd Máx. Under 2.5", value=1.70, step=0.05, disabled=not usar_under25)

    st.subheader("📊 Filtro Estatístico (H2H & Tendência)")
    usar_h2h = st.checkbox("Ativar Análise Estatística", value=True)
    estrategia_empate = st.radio("Estratégia de Empate:", ["Empates Recentes", "Caça à Seca (Atrasados)"], index=0, disabled=not usar_h2h)
    modo_equipas = st.radio("Critério das Equipas:", ["Ambas as equipas (Casa E Fora)", "Pelo menos uma equipa (Casa OU Fora)"], index=1, disabled=not usar_h2h)
    media_max = st.number_input("Média Máx. Golos/Jogo", value=2.65, step=0.05, disabled=not usar_h2h)
    label_val = "Mín. Empates Recentes (últimos 5)" if estrategia_empate == "Empates Recentes" else "Mín. Jogos Seguidos SEM Empatar"
    valor_empate = st.number_input(label_val, min_value=0, max_value=5, value=1, disabled=not usar_h2h)

if st.button("🚀 Iniciar Varredura v3", type="primary", use_container_width=True):
    cfg = {
        "fonte": fonte, "amanha": (dia_opcao == "Amanhã"), "intervalo_min": intervalo_min, "max_jogos": max_jogos,
        "odd1_min": odd1_min, "odd1_max": odd1_max, "oddx_min": oddx_min, "odd2_min": odd2_min, "odd2_max": odd2_max,
        "usar_under25": usar_under25, "under25_max": under25_max, "usar_h2h": usar_h2h,
        "estrategia_empate": estrategia_empate, "modo_equipas": modo_equipas, "media_max": media_max, "valor_empate": valor_empate
    }
    with st.spinner(f"A varrer jogos em {fonte}..."):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            resultados, logs = loop.run_until_complete(executar_varredura_v3(cfg))
        finally:
            loop.close()
        st.session_state.logs_v3 = logs

    if not resultados:
        st.session_state.df_resultados_v3 = pd.DataFrame()
    else:
        linhas = list()
        for i, j in enumerate(resultados, start=1):
            item = {
                "Seq": i, "Confiança": j["estrelas"], "Fonte": j["fonte"], "Hora": j["hora"],
                "Competição": j["liga"], "Jogo": f"{j['casa']} vs {j['fora']}",
                "1": j["o1"], "X": j["ox"], "2": j["o2"],
                "Média Golos": j["media"], "Forma Casa": j["info_casa"], "Forma Fora": j["info_fora"], "Link": j["url"]
            }
            if cfg["usar_under25"]:
                item["Under 2.5"] = j["under25"]
            linhas.append(item)
        st.session_state.df_resultados_v3 = pd.DataFrame(linhas)

for msg in st.session_state.logs_v3:
    st.info(msg)

if st.session_state.df_resultados_v3 is not None:
    df = st.session_state.df_resultados_v3
    if df.empty:
        st.warning("Nenhum jogo encontrado que cumpra todos os critérios.")
    else:
        st.success(f"✅ {len(df)} jogos sequenciais encontrados!")
        st.dataframe(df, use_container_width=True, hide_index=True, column_config={"Link": st.column_config.LinkColumn("Abrir Jogo", display_text="Ver H2H")})
        st.download_button("📥 Exportar CSV", data=df.to_csv(index=False).encode("utf-8-sig"), file_name=f"grade_v3_{datetime.now().strftime('%Y%m%d_%H%M')}.csv", mime="text/csv")
