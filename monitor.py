#!/usr/bin/env python3
"""Markt-monitor: pieken (BTC, NVDA, ANT), memecoin-radar en invloedrijk nieuws/posts.
Stuurt meldingen naar Telegram en schrijft docs/data.json voor het dashboard."""
import json, os, re, time
from pathlib import Path
import requests, feedparser

ROOT = Path(__file__).parent
STATE_F, DATA_F = ROOT / "state.json", ROOT / "docs" / "data.json"
NOW = int(time.time())

CFG = {
    "stocks": ["NVDA", "ANT"],
    "stock_move_pct": 3.0,        # dagbeweging die een melding geeft
    "btc_move_pct_1h": 2.5,       # beweging over ~1 uur
    "meme": {"min_liq": 50_000, "min_vol_h1": 100_000, "min_h1_pct": 40, "min_age_h": 2},
    "x_accounts": ["elonmusk", "realDonaldTrump"],
    "relevance_min": 7,           # Claude-score (0-10) vanaf wanneer je een melding krijgt
    "cooldown_h": 6,
    "gemini_model": "gemini-2.5-flash",   # controleer in AI Studio welk model nu gratis is
    "max_llm_items": 15,
    "kw_prefilter": 3,            # alleen items met minstens deze sleutelwoordscore gaan naar het AI-model
    "rss": [
        "https://news.google.com/rss/search?q=trump+crypto+OR+bitcoin+OR+tariffs+when:12h&hl=en-US&gl=US&ceid=US:en",
        "https://news.google.com/rss/search?q=elon+musk+dogecoin+OR+crypto+OR+X+when:12h&hl=en-US&gl=US&ceid=US:en",
        "https://news.google.com/rss/search?q=memecoin+OR+%22meme+coin%22+when:12h&hl=en-US&gl=US&ceid=US:en",
        "https://news.google.com/rss/search?q=nvidia+OR+anthropic+stock+when:12h&hl=en-US&gl=US&ceid=US:en",
        "https://www.coindesk.com/arc/outboundfeeds/rss/",
        "https://cointelegraph.com/rss",
    ],
}
SYSTEM = """Je bent een nuchtere markt-analist voor één particuliere belegger. Je krijgt een lijst nieuwsitems en posts (JSON met id, bron, tekst).
Beoordeel per item of het de koers kan beïnvloeden van deze watchlist:
- BTC: Bitcoin en de bredere cryptomarkt (ETF-stromen, regulering, security/quantum, grote verkopers of kopers, macro)
- NVDA: NVIDIA (AI-chipvraag, AI-bestedingen, exportregels, cijfers, concurrentie)
- ANT: Anthropic (Nasdaq: ANT; AI-sector, OpenAI/Google-concurrentie, compute-deals, indexopname, analistenkoersdoelen, lock-ups)
- MEME: memecoins in het algemeen (Dogecoin, Shiba Inu, PEPE, Solana-memecoins, TRUMP-coin, nieuwe virale coins)

SCORE per asset, 0 tot 10, voor de kans dat dit binnen uren tot dagen de koers merkbaar beweegt:
0-2 niet relevant of geen aannemelijke koppeling. 3-4 achtergrond. 5-6 merkbaar, kan 1-3% bewegen. 7-8 belangrijk, kan boven ruwweg 3-5% bewegen. 9-10 zeer groot en marktbewegend (bijv. een regelgevingsbesluit, groot verlies of overname, harde uitspraak van Trump of Musk over een munt).
De totale "score" is de hoogste asset-score. Vermeld alleen assets met een score van 3 of hoger.

REGELS (belangrijk, het moet ergens op slaan):
- Er moet een duidelijke, plausibele koppeling zijn tussen het bericht en het asset. Geen vergezochte verbanden.
- Meningen, voorspellingen van commentatoren, clickbait en herhaald of oud nieuws krijgen maximaal 4.
- Posts of uitspraken van Elon Musk of Donald Trump scoren hoog (7+) alleen als ze concreet gaan over een munt, sector, rente, tarieven, regulering of een bedrijf op de watchlist. Grappen, politiek zonder marktlink of algemene meningen: maximaal 3.
- Macro-nieuws (Fed, rente, banen, inflatie, tarieven) raakt BTC en NVDA meestal middelmatig (4-6), tenzij de uitkomst opvallend afwijkt van de verwachting.
- Een gerucht zonder bevestiging krijgt maximaal 6 en zekerheid "laag".
- Geef de richting per asset: "positief", "negatief" of "onzeker". Kies "onzeker" als het effect niet duidelijk één kant op gaat.
- Horizon per asset: "uren", "dagen" of "weken".
- Baseer je uitsluitend op de aangeleverde tekst. Verzin geen cijfers, koersen of feiten. Ontbreekt er iets, verlaag de score en zet zekerheid op "laag".
- Scheid feit van interpretatie: de "reden" noemt eerst het feit uit de tekst en dan kort waarom het de koers raakt. Maximaal 25 woorden, Nederlands.

Geef voor ELK aangeleverd item één resultaat terug (ook als de score laag is). Antwoord uitsluitend met een JSON-array, zonder uitleg eromheen:
[{"id":"...","score":0,"assets":[{"asset":"BTC","impact":0,"richting":"positief|negatief|onzeker","horizon":"uren|dagen|weken"}],"reden":"...","zekerheid":"laag|middel|hoog"}]"""


E = os.environ.get


def get(url, **kw):
    r = requests.get(url, timeout=15, headers={"User-Agent": "markt-monitor/1.0"}, **kw)
    r.raise_for_status()
    return r.json()


def load_state():
    try:
        return json.loads(STATE_F.read_text())
    except Exception:
        return {"init": False, "seen": {}, "items": [], "btc": [], "x_since": None, "log": []}


def telegram(text):
    if not (E("TELEGRAM_TOKEN") and E("TELEGRAM_CHAT_ID")):
        print("[telegram uit]", text); return
    requests.post(f"https://api.telegram.org/bot{E('TELEGRAM_TOKEN')}/sendMessage",
                  json={"chat_id": E("TELEGRAM_CHAT_ID"), "text": text, "disable_web_page_preview": True}, timeout=15)


def notify(text, level="middel", link=""):
    topic, sent = E("NTFY_TOPIC"), False
    if topic:
        h = {"Priority": "high" if level == "hoog" else "default"}
        if link.startswith("https://"):
            h["Click"] = link
        try:
            requests.post(f"https://ntfy.sh/{topic}", data=text.encode("utf-8"), headers=h, timeout=15); sent = True
        except Exception as e:
            print("ntfy fout:", e)
    if E("TELEGRAM_TOKEN") and E("TELEGRAM_CHAT_ID"):
        telegram(text); sent = True
    if not sent:
        print("[geen meldingskanaal ingesteld]", text)


def alert(st, key, level, title, body, link=""):
    last = st["seen"].get(key, 0)
    if NOW - last < CFG["cooldown_h"] * 3600:
        return
    st["seen"][key] = NOW
    icon = {"hoog": "🔴", "middel": "🟠", "laag": "🔵"}.get(level, "🔵")
    notify(f"{icon} {title}\n{body}" + (f"\n{link}" if link else "") + "\n(Geen financieel advies.)", level, link)
    st["log"] = ([{"t": NOW, "level": level, "title": title, "body": body, "link": link}] + st["log"])[:60]


def watch_prices(st, out):
    try:
        d = get("https://api.coingecko.com/api/v3/simple/price",
                params={"ids": "bitcoin", "vs_currencies": "usd", "include_24hr_change": "true"})["bitcoin"]
        p = d["usd"]; st["btc"] = [x for x in st["btc"] if NOW - x[0] < 7200] + [[NOW, p]]
        old = [x for x in st["btc"] if NOW - x[0] >= 3000]
        ch1h = (p / old[-1][1] - 1) * 100 if old else None
        out["watch"]["BTC"] = {"price": p, "ch1h": ch1h, "ch24h": d.get("usd_24h_change")}
        if ch1h is not None and abs(ch1h) >= CFG["btc_move_pct_1h"]:
            alert(st, "btc_move_" + ("up" if ch1h > 0 else "down"), "hoog",
                  f"Bitcoin {ch1h:+.1f}% in ~1 uur", f"Nu ${p:,.0f}. 24u: {d.get('usd_24h_change', 0):+.1f}%.")
    except Exception as e:
        print("btc fout:", e)
    if not E("FINNHUB_KEY"):
        return
    for s in CFG["stocks"]:
        try:
            q = get("https://finnhub.io/api/v1/quote", params={"symbol": s, "token": E("FINNHUB_KEY")})
            out["watch"][s] = {"price": q["c"], "ch24h": q["dp"], "prev": q["pc"]}
            if q["dp"] is not None and abs(q["dp"]) >= CFG["stock_move_pct"]:
                alert(st, f"stock_{s}_{time.strftime('%Y%m%d')}", "middel",
                      f"{s} {q['dp']:+.1f}% vandaag", f"Nu ${q['c']:.2f} (vorige slot ${q['pc']:.2f}).")
        except Exception as e:
            print(s, "fout:", e)


def meme_scan(st, out):
    c, m = {}, CFG["meme"]
    for u in ("https://api.dexscreener.com/token-boosts/top/v1", "https://api.dexscreener.com/token-profiles/latest/v1"):
        try:
            for t in get(u) or []:
                c[(t["chainId"], t["tokenAddress"])] = 1
        except Exception as e:
            print("dexscreener fout:", e)
    by = {}
    for ch, a in list(c)[:80]:
        by.setdefault(ch, []).append(a)
    best = {}
    for ch, addrs in by.items():
        for i in range(0, len(addrs), 30):
            try:
                for p in get(f"https://api.dexscreener.com/tokens/v1/{ch}/{','.join(addrs[i:i+30])}") or []:
                    liq = (p.get("liquidity") or {}).get("usd") or 0
                    k = (p["chainId"], p["baseToken"]["address"])
                    if k not in best or liq > best[k][0]:
                        best[k] = (liq, p)
            except Exception as e:
                print("pairs fout:", e)
    rows = []
    for k, (liq, p) in best.items():
        pc, vol = p.get("priceChange") or {}, p.get("volume") or {}
        age = (NOW * 1000 - p["pairCreatedAt"]) / 3.6e6 if p.get("pairCreatedAt") else None
        row = {"sym": p["baseToken"]["symbol"], "name": p["baseToken"]["name"], "chain": p["chainId"],
               "h1": pc.get("h1"), "h24": pc.get("h24"), "vol1h": vol.get("h1"), "liq": liq,
               "fdv": p.get("fdv"), "age_h": age, "url": p.get("url"), "flags": []}
        if age is not None and age < 24: row["flags"].append("minder dan 24 uur oud")
        if p.get("fdv") and liq and p["fdv"] / liq > 50: row["flags"].append("weinig liquiditeit t.o.v. waarde")
        rows.append(row)
        ok = (row["h1"] or 0) >= m["min_h1_pct"] and liq >= m["min_liq"] and (row["vol1h"] or 0) >= m["min_vol_h1"] \
            and (age is None or age >= m["min_age_h"])
        if ok:
            alert(st, f"meme_{k[0]}_{k[1]}", "hoog", f"Memecoin-piek: {row['sym']} ({row['chain']}) {row['h1']:+.0f}% in 1 uur",
                  f"Volume 1u ${row['vol1h']:,.0f}, liquiditeit ${liq:,.0f}. "
                  + ("Let op: " + "; ".join(row["flags"]) + ". " if row["flags"] else "")
                  + "Pump-and-dump- en rug-pull-risico is hoog; dit is geen koopsignaal.", row["url"] or "")
    rows.sort(key=lambda r: r["h1"] or -999, reverse=True)
    out["memes"] = rows[:10]
    try:
        out["trending"] = [{"sym": i["item"]["symbol"], "name": i["item"]["name"]}
                           for i in get("https://api.coingecko.com/api/v3/search/trending")["coins"][:7]]
    except Exception as e:
        print("trending fout:", e)


def collect_items(st):
    items = []
    for u in CFG["rss"]:
        try:
            for e in feedparser.parse(u).entries[:25]:
                items.append({"id": e.get("id") or e.get("link"), "bron": "nieuws", "titel": e.get("title", "")[:200], "tekst": (e.get("title", "") + ". " + re.sub("<[^>]+>", "", e.get("summary", "")))[:400], "link": e.get("link", "")})
        except Exception as e:
            print("rss fout:", e)
    if E("X_BEARER_TOKEN") and CFG["x_accounts"]:
        try:
            q = "(" + " OR ".join("from:" + a for a in CFG["x_accounts"]) + ") -is:retweet"
            prm = {"query": q, "max_results": 10, "tweet.fields": "created_at", "expansions": "author_id", "user.fields": "username"}
            if st.get("x_since"): prm["since_id"] = st["x_since"]
            r = requests.get("https://api.x.com/2/tweets/search/recent", params=prm,
                             headers={"Authorization": "Bearer " + E("X_BEARER_TOKEN")}, timeout=15).json()
            users = {u["id"]: u["username"] for u in r.get("includes", {}).get("users", [])}
            for t in r.get("data", []):
                items.append({"id": "x" + t["id"], "bron": "X", "titel": "",  "tekst": f"@{users.get(t['author_id'], '?')}: {t['text']}"[:400],
                              "link": f"https://x.com/i/status/{t['id']}"})
            if r.get("meta", {}).get("newest_id"): st["x_since"] = r["meta"]["newest_id"]
        except Exception as e:
            print("X fout:", e)
    return items


KW = {3: ["bitcoin", "btc", "nvidia", "nvda", "anthropic", "memecoin", "meme coin", "dogecoin", "doge", "shiba", "pepe"],
      2: ["trump", "musk", "elon", "truth social"],
      1: ["etf", "sec ", "tariff", "fed ", "rate cut", "rate hike", "ban", "hack", "exploit", "crash", "surge",
          "soar", "plunge", "lawsuit", "approve", "launch", "stablecoin", "quantum"]}


def kw_score(text):
    t = text.lower()
    return min(10, sum(w for w, ks in KW.items() for k in ks if k in t))


def llm_score(items):
    key = E("GEMINI_API_KEY")
    if not key:
        return None
    body = {"systemInstruction": {"parts": [{"text": SYSTEM}]},
            "contents": [{"role": "user", "parts": [{"text": json.dumps(items, ensure_ascii=False)}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}}
    r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{CFG['gemini_model']}:generateContent",
                      headers={"x-goog-api-key": key}, json=body, timeout=60)
    r.raise_for_status()
    txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    return {x["id"]: x for x in json.loads(txt)}


ASSETS = ["BTC", "NVDA", "ANT", "MEME"]
ASSET_KW = {"BTC": ["bitcoin", "btc"], "NVDA": ["nvidia", "nvda"], "ANT": ["anthropic"],
            "MEME": ["memecoin", "meme coin", "dogecoin", "doge", "shiba", "pepe", "bonk", "trump coin"]}
KEEP_H = 36


def kw_assets(text):
    t = text.lower()
    return [a for a, ks in ASSET_KW.items() if any(k in t for k in ks)]


def norm_imp(r):
    imp = {}
    for a in r.get("assets") or []:
        try:
            if isinstance(a, str):
                name, i, ri, hor = a, r.get("score", 0), r.get("richting"), ""
            else:
                name, i, ri, hor = a.get("asset"), a.get("impact", 0), a.get("richting"), a.get("horizon", "")
            name = str(name or "").upper().split(":")[0].replace("MEMECOINS", "MEME").replace("MEMECOIN", "MEME")
            if name in ASSETS:
                val = [max(0, min(10, int(i))), ri if ri in ("positief", "negatief", "onzeker") else "onzeker", hor or ""]
                if name not in imp or val[0] > imp[name][0]:
                    imp[name] = val
        except Exception:
            continue
    return imp


def judge(st):
    backfill = "news" not in st           # eerste keer met nieuwslijst: alles ophalen, geen pushmeldingen
    if backfill:
        st["news"], st["items"] = [], []
    items = [i for i in collect_items(st) if i["id"] and i["id"] not in st["items"]]
    st["items"] = (st["items"] + [i["id"] for i in items])[-800:]
    quiet = backfill or not st["init"]
    for i in items:
        i["kw"] = kw_score(i["tekst"])
    news = {n["id"]: n for n in st["news"]}
    for i in items:
        if i["kw"] >= 2:
            news[i["id"]] = {"id": i["id"], "t": NOW, "bron": i["bron"], "titel": i.get("titel") or i["tekst"][:140],
                             "link": i["link"], "kw": i["kw"], "ai": False,
                             "imp": {a: [min(i["kw"], 6), "onzeker", ""] for a in kw_assets(i["tekst"])}}
    cand = sorted([i for i in items if i["kw"] >= CFG["kw_prefilter"]], key=lambda i: -i["kw"])[:CFG["max_llm_items"]]
    res = None
    if cand:
        try:
            res = llm_score([{"id": i["id"], "bron": i["bron"], "tekst": i["tekst"]} for i in cand])
        except Exception as e:
            print("AI-beoordeling mislukt, terugval op sleutelwoorden:", e)
    for i in cand:
        r = res.get(i["id"]) if res else None
        if r:
            imp = norm_imp(r)
            sc = max([v[0] for v in imp.values()] + [0])
            n = news.setdefault(i["id"], {"id": i["id"], "t": NOW, "bron": i["bron"], "titel": i.get("titel") or i["tekst"][:140],
                                          "link": i["link"], "kw": i["kw"]})
            n.update({"ai": True, "score": sc, "imp": imp, "reden": r.get("reden", ""), "zekerheid": r.get("zekerheid", "")})
            if sc >= CFG["relevance_min"] and not quiet:
                names = ", ".join(imp)
                richt = "/".join(sorted({v[1] for v in imp.values() if v[0] >= CFG["relevance_min"]})) or "onzeker"
                alert(st, "item_" + i["id"], "hoog" if sc >= 9 else "middel",
                      f"{names}: {richt} (score {sc}, {i['bron']})",
                      f"{r.get('reden', '')} Zekerheid: {r.get('zekerheid', '?')}.\n\u201c{i['tekst'][:160]}\u201d", i["link"])
        elif res is None and i["kw"] >= CFG["relevance_min"] and not quiet:
            alert(st, "item_" + i["id"], "middel", f"{i['bron']}: mogelijk relevant (sleutelwoorden)",
                  f"\u201c{i['tekst'][:200]}\u201d", i["link"])
    st["news"] = sorted([n for n in news.values() if NOW - n["t"] < KEEP_H * 3600], key=lambda n: -n["t"])[:80]


def main():
    st = load_state()
    out = {"updated": NOW, "watch": {}, "memes": [], "trending": []}
    for step in (watch_prices, meme_scan):
        try: step(st, out)
        except Exception as e: print(step.__name__, "fout:", e)
    try: judge(st)
    except Exception as e: print("judge fout:", e)
    st["init"] = True
    st["seen"] = {k: v for k, v in st["seen"].items() if NOW - v < 86400 * 3}
    out["log"] = st["log"]
    out["news"] = st.get("news", [])
    DATA_F.parent.mkdir(exist_ok=True)
    DATA_F.write_text(json.dumps(out, ensure_ascii=False))
    STATE_F.write_text(json.dumps(st, ensure_ascii=False))


if __name__ == "__main__":
    main()
