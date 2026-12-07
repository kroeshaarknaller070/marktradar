#!/usr/bin/env python3
"""Marktradar v2 (trader-dashboard): BTC, NVDA, ANT + grote memecoins + radar voor nieuwe memecoins.
Berekent trend/momentum/risico/niveaus, laat een AI nieuws en onderzoek schrijven, stuurt meldingen
(ntfy/Telegram) en schrijft docs/data.json voor het dashboard. Geen financieel advies."""
import calendar, datetime as dt, json, math, os, re, statistics, time
from pathlib import Path
import requests, feedparser

ROOT = Path(__file__).parent
STATE_F, DATA_F = ROOT / "state.json", ROOT / "docs" / "data.json"
NOW = int(time.time())
E = os.environ.get
HEALTH = {}   # bron -> (True=ok | False=fout | None=niet ingesteld, melding)


def mark(src, state, msg=""):
    HEALTH[src] = (state, str(msg)[:90])

CFG = {
    "stocks": ["NVDA", "ANT"],
    "bench": "QQQ",              # Nasdaq-100-ETF als maatstaf voor het aandelenklimaat
    "sec_ua": "Marktradar persoonlijk jouwnaam@voorbeeld.nl",   # VERVANG door je eigen naam en echte e-mailadres: de SEC weigert anders (403)
    "sec_forms": ("8-K", "10-Q", "10-K", "S-1", "424B", "SC 13", "6-K"),
    "majors": {"DOGE": "dogecoin", "SHIB": "shiba-inu", "PEPE": "pepe", "BONK": "bonk", "WIF": "dogwifcoin", "TRUMP": "official-trump"},
    "names": {"BTC": "Bitcoin", "NVDA": "NVIDIA", "ANT": "Anthropic", "MEME": "Memecoins", "DOGE": "Dogecoin", "SHIB": "Shiba Inu",
              "PEPE": "Pepe", "BONK": "Bonk", "WIF": "dogwifhat", "TRUMP": "Official Trump"},
    "stock_move_pct": 3.0,
    "btc_move_pct_1h": 2.5,
    "gt_networks": ["solana", "base", "bsc"],      # ketens voor de zoektocht naar nieuwe memecoins (GeckoTerminal, gratis)
    "nc_max_age_h": 72,                            # alleen coins jonger dan dit tellen als "nieuw"
    "nc_min_liq": 10_000,                          # onder dit bedrag aan liquiditeit tonen we een coin niet
    "nc_alert": {"min_liq": 50_000, "min_vol_h1": 20_000},
    "relevance_min": 7,           # AI-score (0-10) vanaf wanneer je een melding krijgt
    "cooldown_h": 6,
    "slow_h": 6,                  # historie, marktklimaat en AI-onderzoek vernieuwen om de zoveel uur
    # het script probeert deze modellen in volgorde en gebruikt de eerste die werkt (404 = naam bestaat niet meer, 429 = limiet bereikt)
    "gemini_models": ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3-flash-preview", "gemini-2.5-flash-lite", "gemini-2.5-flash"],
    "max_llm_items": 15,
    "kw_prefilter": 3,
    # eigen posities (optioneel): {"NVDA": {"entry": 180.0, "stop": 170.0, "target": 200.0}}  -> melding als stop of doel geraakt wordt
    "positions": {},
    # besluitdagen (tweede dag) van de Fed-vergaderingen, volgens federalreserve.gov; gebruikt om te meten wat jouw assets op die dagen deden
    "fomc_hist": ["2025-12-10", "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16", "2026-10-28"],
    "events": [   # vaste gebeurtenissen: pas zelf aan (datum als JJJJ-MM-DD)
        {"date": "2026-12-09", "tekst": "Fed-rentebesluit (20:00 Nederlandse tijd)", "kb": "fomc", "assets": ["BTC", "NVDA", "ANT", "MEME"]},
    ],
    "rss": [
        "https://news.google.com/rss/search?q=bitcoin+OR+btc+when:12h&hl=en-US&gl=US&ceid=US:en",
        "https://news.google.com/rss/search?q=dogecoin+OR+memecoin+OR+%22shiba+inu%22+OR+pepe+coin+when:12h&hl=en-US&gl=US&ceid=US:en",
        "https://news.google.com/rss/search?q=elon+musk+crypto+OR+dogecoin+OR+%22X+Money%22+when:12h&hl=en-US&gl=US&ceid=US:en",
        "https://news.google.com/rss/search?q=trump+crypto+OR+bitcoin+OR+tariffs+when:12h&hl=en-US&gl=US&ceid=US:en",
        "https://news.google.com/rss/search?q=nvidia+OR+nvda+when:12h&hl=en-US&gl=US&ceid=US:en",
        "https://news.google.com/rss/search?q=anthropic+IPO+OR+%22anthropic+stock%22+OR+%22ANT+stock%22+when:12h&hl=en-US&gl=US&ceid=US:en",
        "https://www.coindesk.com/arc/outboundfeeds/rss/",
        "https://cointelegraph.com/rss",
    ],
}

# ----------------------------------------------------------------------------------------------
# PROMPT 1: nieuws beoordelen (elke run)
# ----------------------------------------------------------------------------------------------
SYSTEM = """Je bent een nuchtere markt-analist voor één particuliere belegger. Je krijgt JSON: "items" (lijst met id, bron, tekst) en "kalibratie" (gemeten gemiddelde koersbeweging na eerder nieuws van deze klasse; kan leeg zijn).
Gebruik de kalibratie om je scores te ijken: als nieuws van klasse "groot" voor een asset in de praktijk weinig bewoog, wees dan terughoudender.
Beoordeel per item of het de koers kan beïnvloeden van deze watchlist:
- BTC: Bitcoin en de bredere cryptomarkt (ETF-stromen, regulering, security/quantum, grote verkopers of kopers, macro)
- NVDA: NVIDIA (AI-chipvraag, AI-bestedingen, exportregels, cijfers, concurrentie)
- ANT: Anthropic (Nasdaq: ANT; AI-sector, OpenAI/Google-concurrentie, compute-deals, indexopname, analistenkoersdoelen, lock-ups)
- MEME: memecoins in het algemeen (Dogecoin, Shiba Inu, PEPE, Bonk, dogwifhat, TRUMP-coin, nieuwe virale coins)

SCORE per asset, 0 tot 10, voor de kans dat dit binnen uren tot dagen de koers merkbaar beweegt:
0-2 niet relevant of geen aannemelijke koppeling. 3-4 achtergrond. 5-6 merkbaar, kan 1-3% bewegen. 7-8 belangrijk, kan boven ruwweg 3-5% bewegen. 9-10 zeer groot en marktbewegend.
Vermeld alleen assets met een score van 3 of hoger.

REGELS (het moet ergens op slaan):
- Er moet een duidelijke, plausibele koppeling zijn tussen het bericht en het asset. Geen vergezochte verbanden.
- "DOGE" kan ook het Amerikaanse Department of Government Efficiency zijn. Dat heeft niets met de munt Dogecoin te maken: geef dan geen MEME-score.
- Meningen, voorspellingen van commentatoren, clickbait en herhaald of oud nieuws: maximaal 4.
- Posts of uitspraken van Elon Musk of Donald Trump scoren hoog (7+) alleen als ze concreet gaan over een munt, sector, rente, tarieven, regulering of een bedrijf op de watchlist. Grappen of politiek zonder marktlink: maximaal 3.
- Macro-nieuws (Fed, rente, banen, inflatie, tarieven) raakt BTC en NVDA meestal middelmatig (4-6), tenzij de uitkomst opvallend afwijkt van de verwachting.
- Een gerucht zonder bevestiging: maximaal 6 en zekerheid "laag".
- Richting per asset: "positief", "negatief" of "onzeker". Horizon: "uren", "dagen" of "weken".
- Baseer je uitsluitend op de aangeleverde tekst. Verzin geen cijfers, koersen of feiten.
- De "reden" noemt eerst het feit uit de tekst en dan kort waarom het de koers raakt. Maximaal 25 woorden, Nederlands.

Geef voor ELK item één resultaat. Antwoord uitsluitend met een JSON-array:
[{"id":"...","score":0,"assets":[{"asset":"BTC","impact":0,"richting":"positief|negatief|onzeker","horizon":"uren|dagen|weken"}],"reden":"...","zekerheid":"laag|middel|hoog","historisch":{"vergelijkbaar":"...","beweging_pct":0}}]

"historisch": noem één echt, bekend vergelijkbaar voorval uit het verleden en hoeveel de koers van het belangrijkste asset daarna ongeveer bewoog in procenten (positief of negatief), bijvoorbeeld de maand en het jaar erbij. Vul dit ALLEEN in als je het zeker weet. Is er geen betrouwbaar precedent, zet dan "vergelijkbaar":"" en "beweging_pct":null. Verzin nooit een voorval of percentage."""

# ----------------------------------------------------------------------------------------------
# PROMPT 2: onderzoek als trader (elke slow_h uur)
# ----------------------------------------------------------------------------------------------
RESEARCH = """Je bent een ervaren, nuchtere trader die voor één particuliere belegger per asset een onderzoeksnotitie schrijft.
Je krijgt JSON met per asset: koers, indicatoren (RSI, MA50, MA200, volatiliteit per dag, rendement 7d/30d), een regelgebaseerde score
(trend, momentum, nieuws, risico, betrouwbaarheid), niveaus (steun, weerstand, ongeldig-niveau, doel), recent nieuws met AI-impact, en aankomende events.
Doel: de belegger helpen een eigen, goed afgewogen beslissing te nemen. Je geeft GEEN koop- of verkoopadvies en geen koersvoorspelling.

Denk als trader:
- Eerst risico, dan rendement. Wat kan er misgaan, en bij welke koers is het beeld ongeldig?
- Is het nieuws waarschijnlijk al ingeprijsd? Een koers die al sterk is bewogen vóór het nieuws, is vaak al verwerkt. Beoordeel dit voorzichtig.
- Kijk naar events (rentebesluit, cijfers): vlak ervoor is het risico groter en de informatie dunner.
- Weeg liquiditeit en spreiding: memecoins zijn grillig en BTC, NVDA, ANT en memecoins bewegen vaak samen mee (risk-on). Noem dat in "correlatie".
- "Geen trade, afwachten" is een volwaardige uitkomst. Forceer geen kans als het beeld onduidelijk is.
- Is er weinig koershistorie (zoals bij ANT, sinds 19 november genoteerd), zeg dat dan: MA50/MA200 en trend zijn dan onbetrouwbaar.

REGELS:
- Gebruik uitsluitend de aangeleverde data. Verzin geen cijfers, koersen, nieuws of events. Ontbreekt iets, zeg dat.
- Scheid feit van interpretatie. Wees concreet en kort. Nederlands. Geen opsommingen langer dan 2 punten per lijst.
- "bull" en "bear" zijn de sterkste argumenten voor en tegen een stijging, elk maximaal 20 woorden.
- "ingeprijsd": laag, middel of hoog, met een toelichting van maximaal 20 woorden.
- "verandert_mijn_beeld": wat zou het beeld ongeldig maken (een koersniveau of gebeurtenis), maximaal 25 woorden.
- "katalysatoren": maximaal 3 uit de aangeleverde events of nieuwsitems, met wanneer.

Antwoord uitsluitend met JSON:
{"markt":"2-3 zinnen over het totaalbeeld en de grootste risico's nu","correlatie":"1-2 zinnen over hoe gelijk de assets bewegen en wat dat betekent voor spreiding",
 "assets":{"BTC":{"samenvatting":"max 35 woorden","bull":["..."],"bear":["..."],"katalysatoren":[{"wat":"...","wanneer":"..."}],"ingeprijsd":"laag|middel|hoog","ingeprijsd_toelichting":"...","verandert_mijn_beeld":"..."}}}"""

# ----------------------------------------------------------------------------------------------
# Hulpfuncties
# ----------------------------------------------------------------------------------------------
def get(url, params=None, headers=None):
    r = requests.get(url, params=params, timeout=20, headers={"User-Agent": "markt-monitor/2.0", **(headers or {})})
    r.raise_for_status()
    return r.json()


def cg(path, **params):
    h = {"x-cg-demo-api-key": E("COINGECKO_KEY")} if E("COINGECKO_KEY") else {}
    return get("https://api.coingecko.com/api/v3" + path, params, h)


def rnd(x, d=6):
    return None if x is None else float(f"{x:.{d}g}")


def load_state():
    try:
        return json.loads(STATE_F.read_text())
    except Exception:
        return {}


def telegram(text):
    requests.post(f"https://api.telegram.org/bot{E('TELEGRAM_TOKEN')}/sendMessage",
                  json={"chat_id": E("TELEGRAM_CHAT_ID"), "text": text, "disable_web_page_preview": True}, timeout=15)


def notify(text, level="middel", link=""):
    sent = False
    if E("NTFY_TOPIC"):
        h = {"Priority": "high" if level == "hoog" else "default"}
        if link.startswith("https://"):
            h["Click"] = link
        try:
            requests.post(f"https://ntfy.sh/{E('NTFY_TOPIC')}", data=text.encode("utf-8"), headers=h, timeout=15)
            sent = True
        except Exception as e:
            print("ntfy fout:", e)
    if E("TELEGRAM_TOKEN") and E("TELEGRAM_CHAT_ID"):
        try:
            telegram(text); sent = True
        except Exception as e:
            print("telegram fout:", e)
    if not sent:
        print("[geen meldingskanaal ingesteld]", text)


def alert(st, key, level, title, body, link=""):
    if NOW - st["seen"].get(key, 0) < CFG["cooldown_h"] * 3600:
        return
    st["seen"][key] = NOW
    icon = {"hoog": "🔴", "middel": "🟠", "laag": "🔵"}.get(level, "🔵")
    notify(f"{icon} {title}\n{body}" + (f"\n{link}" if link else "") + "\n(Geen financieel advies.)", level, link)
    st["log"] = ([{"t": NOW, "level": level, "title": title, "body": body, "link": link}] + st["log"])[:60]


GOOD_MODEL = [None]
_MODELS = [None]


def gemini_models(key):
    """Vraag aan Google welke modellen deze sleutel kan gebruiken (voorkomt verouderde namen)."""
    if _MODELS[0] is not None:
        return _MODELS[0], ""
    try:
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 200},
                         headers={"x-goog-api-key": key}, timeout=20)
        r.raise_for_status()
        names = [m["name"].split("/", 1)[1] for m in r.json().get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
    except Exception as e:
        return [], f"modellenlijst niet op te halen: {e}"
    bad = ("image", "tts", "live", "audio", "embedding", "robotics", "computer", "imagen", "veo", "lyria", "learnlm", "gemma", "aqa", "research", "pro", "vision", "customtools")
    names = [n for n in names if n.startswith("gemini") and not any(b in n for b in bad)]
    pref = [m for m in CFG["gemini_models"] if m in names]
    rest = sorted([n for n in names if n not in pref], reverse=True)
    rest.sort(key=lambda n: 0 if "lite" in n else 1)       # stabiele sortering: lite-modellen eerst (hogere gratis limiet)
    _MODELS[0] = pref + rest
    return _MODELS[0], ""


def gemini_json(system, payload):
    key = E("GEMINI_API_KEY")
    if not key:
        mark("Gemini (AI)", None, "GEMINI_API_KEY ontbreekt")
        return None
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": json.dumps(payload, ensure_ascii=False)}]}],
            "generationConfig": {"responseMimeType": "application/json"}}
    found, lerr = gemini_models(key)
    base = found or CFG["gemini_models"]
    order = ([GOOD_MODEL[0]] if GOOD_MODEL[0] else []) + [m for m in base if m != GOOD_MODEL[0]]
    last = lerr
    for model in order[:6]:
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": key}, json=body, timeout=90)
            if r.status_code in (404, 429, 503):
                last = f"{model}: {r.status_code} {r.text[:120]}"
                print("gemini", last)
                if model == GOOD_MODEL[0]:
                    GOOD_MODEL[0] = None
                continue
            r.raise_for_status()
            txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            txt = re.sub(r"^```(?:json)?|```$", "", txt.strip(), flags=re.M).strip()
            out = json.loads(txt)
            GOOD_MODEL[0] = model
            mark("Gemini (AI)", True, "model: " + model)
            return out
        except Exception as e:
            last = f"{model}: {str(e)[:120]}"
            print("gemini", last)
            continue
    extra = f" (beschikbaar voor je sleutel: {', '.join((found or [])[:5]) or 'onbekend'})"
    mark("Gemini (AI)", False, last + extra)
    raise RuntimeError("Gemini: geen enkel model werkte (" + last + ")")


def px_crypto():
    out = {}
    pairs = {"BTC": "BTC-USD", **{k: k + "-USD" for k in CFG["majors"]}}
    err = ""
    for a, p in pairs.items():
        try:
            out[a] = float(get(f"https://api.coinbase.com/v2/prices/{p}/spot")["data"]["amount"])
        except Exception as e:
            err = str(e); print("coinbase", a, e)
    mark("Koersen crypto (Coinbase)", len(out) > 0, err if len(out) == 0 else (f"{len(pairs) - len(out)} coins ontbreken" if len(out) < len(pairs) else ""))
    miss = [a for a in pairs if a not in out]
    if miss:
        ids = {"BTC": "bitcoin", **CFG["majors"]}
        try:
            d = cg("/simple/price", ids=",".join(ids[a] for a in miss), vs_currencies="usd")
            for a in miss:
                if ids[a] in d:
                    out[a] = d[ids[a]]["usd"]
            mark("Koersen crypto (CoinGecko terugval)", True)
        except Exception as e:
            mark("Koersen crypto (CoinGecko terugval)", False, e); print("coingecko terugval:", e)
    return out


def px_stocks():
    out = {}
    if not E("FINNHUB_KEY"):
        mark("Koersen aandelen (Finnhub)", None, "FINNHUB_KEY ontbreekt")
        return out
    err = ""
    for s in [*CFG["stocks"], CFG["bench"]]:
        try:
            q = get("https://finnhub.io/api/v1/quote", {"symbol": s, "token": E("FINNHUB_KEY")})
            if q.get("c"):
                out[s] = {"price": q["c"], "ch24h": q.get("dp"), "prev": q.get("pc")}
        except Exception as e:
            err = str(e); print(s, "quote fout:", e)
    mark("Koersen aandelen (Finnhub)", len(out) > 0, err)
    return out


def slow_fetch(st):
    """Historie (dagkoersen en volume), marktklimaat en earnings. Draait om de paar uur."""
    h = st.setdefault("hist", {})
    vv = st.setdefault("vol", {})
    key = E("COINGECKO_KEY")
    ids = {"BTC": "bitcoin", **CFG["majors"]}
    okn, err = 0, ""
    for a, cid in ids.items():
        try:
            d = cg(f"/coins/{cid}/market_chart", vs_currency="usd", days=365, interval="daily")
            byday, byvol = {}, {}
            for t, p in d["prices"]:
                byday[dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).strftime("%Y-%m-%d")] = p
            for t, v in d.get("total_volumes", []):
                byvol[dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).strftime("%Y-%m-%d")] = v
            h[a] = [[k, rnd(v, 8)] for k, v in sorted(byday.items())][-400:]
            vv[a] = [[k, rnd(v, 6)] for k, v in sorted(byvol.items())][-400:]
            okn += 1
        except Exception as e:
            err = str(e); print("historie", a, e)
        time.sleep(1 if key else 13)       # zonder sleutel is CoinGecko streng (±5 aanroepen per minuut)
    mark("Historie crypto (CoinGecko)", okn > 0, err if okn < len(ids) else "")
    if E("TWELVEDATA_KEY"):
        okn, err = 0, ""
        for s_ in [*CFG["stocks"], CFG["bench"]]:
            try:
                d = get("https://api.twelvedata.com/time_series",
                        {"symbol": s_, "interval": "1day", "outputsize": 400, "apikey": E("TWELVEDATA_KEY")})
                vals = list(reversed(d["values"]))
                h[s_] = [[v["datetime"][:10], float(v["close"])] for v in vals]
                vv[s_] = [[v["datetime"][:10], float(v.get("volume") or 0)] for v in vals]
                okn += 1
            except Exception as e:
                err = str(e); print("historie", s_, e)
            time.sleep(9)                    # gratis limiet: 8 aanroepen per minuut
        mark("Historie aandelen (Twelve Data)", okn > 0, err if okn < len(CFG["stocks"]) + 1 else "")
    else:
        mark("Historie aandelen (Twelve Data)", None, "TWELVEDATA_KEY ontbreekt: geen trend voor NVDA/ANT")
    m = st.setdefault("market", {})
    try:
        f = get("https://api.alternative.me/fng/", {"limit": 1})["data"][0]
        m["fng"], m["fng_t"] = int(f["value"]), f["value_classification"]
        mark("Fear & Greed", True)
    except Exception as e:
        mark("Fear & Greed", False, e); print("fear&greed", e)
    try:
        m["btc_dom"] = round(cg("/global")["data"]["market_cap_percentage"]["btc"], 1)
    except Exception as e:
        print("dominantie", e)
    ev = []
    if E("FINNHUB_KEY"):
        today = dt.date.today()
        for s_ in CFG["stocks"]:
            try:
                c = get("https://finnhub.io/api/v1/calendar/earnings",
                        {"from": str(today), "to": str(today + dt.timedelta(days=90)), "symbol": s_, "token": E("FINNHUB_KEY")})
                for x in (c.get("earningsCalendar") or [])[:1]:
                    ev.append({"date": x["date"], "tekst": f"{s_}: kwartaalcijfers", "kb": "earnings", "assets": [s_]})
            except Exception as e:
                print("earnings", s_, e)
    st["events_auto"] = ev
    st["slow_t"] = NOW
    st["bt"] = backtest_all(st)
    try:
        st["fomcfx"] = fomc_effect(st)
    except Exception as e:
        print("fomc-effect fout:", e)

# ----------------------------------------------------------------------------------------------
# Indicatoren en score (transparante regels, geen AI)
# ----------------------------------------------------------------------------------------------
def sma(c, n):
    return sum(c[-n:]) / n if len(c) >= n else None


def rsi(c, n=14):
    if len(c) < n + 1:
        return None
    g = l = 0.0
    for i in range(len(c) - n, len(c)):
        d = c[i] - c[i - 1]
        g += max(d, 0); l += max(-d, 0)
    return 100.0 if l == 0 else 100 - 100 / (1 + g / l)


def vol_pct(c, n=30):
    r = [math.log(c[i] / c[i - 1]) for i in range(max(1, len(c) - n), len(c)) if c[i - 1] > 0 and c[i] > 0]
    return statistics.pstdev(r) * 100 if len(r) >= 5 else None


def ret(c, n):
    return (c[-1] / c[-1 - n] - 1) * 100 if len(c) > n and c[-1 - n] else None


def atr_c(c, n=14):
    """Gemiddelde absolute dagbeweging (op slotkoersen) als eenvoudige ATR."""
    d = [abs(c[i] - c[i - 1]) for i in range(max(1, len(c) - n), len(c))]
    return sum(d) / len(d) if len(d) >= 5 else None


def tm_score(c):
    """Trend en momentum (zonder nieuws): dezelfde regels als in build_asset, ook gebruikt voor de backtest."""
    if len(c) < 8:
        return None, None
    price = c[-1]; t = 0
    s50, s200 = sma(c, 50), sma(c, 200)
    if s50: t += 1 if price > s50 else -1
    if s200: t += 1 if price > s200 else -1
    if not s50:
        r = ret(c, 30) if ret(c, 30) is not None else ret(c, 7)
        if r is not None: t += 1 if r > 3 else -1 if r < -3 else 0
    m = 0; rv = rsi(c)
    if rv is not None:
        if 55 <= rv < 75: m += 1
        elif rv < 45: m -= 1
    r7 = ret(c, 7)
    if r7 is not None: m += 1 if r7 > 3 else -1 if r7 < -3 else 0
    return max(-2, min(2, t)), max(-2, min(2, m))


def calc_levels(price, lo20, hi20, hi60, vol, atr):
    if not (price and lo20 and hi20 and vol):
        return {}
    sig = vol / 100
    support = lo20
    stop = min(support * 0.99, price - 2 * atr) if atr else min(support * 0.99, price * (1 - 1.5 * sig))
    res = hi20 if hi20 > price * 1.01 else (hi60 if hi60 and hi60 > price * 1.01 else None)
    target = min(res if res else price * (1 + 3 * sig), price * (1 + 5 * sig))   # doel nooit verder dan ~5 dagelijkse schommelingen
    risk_d = price - stop
    return {"support": rnd(support), "resistance": rnd(res), "stop": rnd(stop), "target": rnd(target),
            "stop_pct": rnd((stop / price - 1) * 100, 3), "target_pct": rnd((target / price - 1) * 100, 3),
            "rr": rnd((target - price) / risk_d, 3) if risk_d > 0 else None}


def bt_rows(c, horizon=10):
    """Loop de regels dag voor dag door de historie (alleen vooruitkijken naar wat daarna gebeurde)."""
    n, rows = len(c), []
    for i in range(60, n - 3):
        w = c[:i + 1]
        tr, mo = tm_score(w)
        if tr is None:
            continue
        tot = tr + mo
        f3 = (c[i + 3] / c[i] - 1) * 100
        f7 = (c[i + 7] / c[i] - 1) * 100 if i + 7 < n else None
        ok, R = False, None
        if tot >= 2:
            v = vol_pct(w)
            lv = calc_levels(c[i], min(w[-20:]), max(w[-20:]), max(w[-60:]), v, atr_c(w))
            if lv and v is not None and v < 3.5 and lv.get("rr") and lv["rr"] >= 2:
                ok = True
                stop, tg = lv["stop"], lv["target"]
                for j in range(i + 1, min(n, i + 1 + horizon)):
                    if c[j] <= stop: R = -1.0; break
                    if c[j] >= tg: R = lv["rr"]; break
                else:
                    if i + horizon < n:
                        R = (c[i + horizon] - c[i]) / (c[i] - stop)
        rows.append({"i": i, "tot": tot, "f3": f3, "f7": f7, "ok": ok, "R": R})
    return rows


def _st(v):
    return {"n": len(v), "f3": rnd(sum(v) / len(v), 3) if v else None, "up": round(100 * sum(1 for x in v if x > 0) / len(v)) if v else None}


def bt_summary(rows):
    if len(rows) < 30:
        return None
    half = len(rows) // 2
    bull = [r for r in rows if r["tot"] >= 1]
    out = {"dagen": len(rows), "basis": _st([r["f3"] for r in rows]), "opwaarts": _st([r["f3"] for r in bull]),
           "neutraal": _st([r["f3"] for r in rows if -1 < r["tot"] < 1]), "neerwaarts": _st([r["f3"] for r in rows if r["tot"] <= -1]),
           "opwaarts_h1": _st([r["f3"] for r in bull if r in rows[:half]])["f3"], "opwaarts_h2": _st([r["f3"] for r in bull if r in rows[half:]])["f3"]}
    Rs = [r["R"] for r in rows if r["ok"] and r["R"] is not None]
    out["setup"] = {"n": len(Rs), "win": round(100 * sum(1 for x in Rs if x > 0) / len(Rs)) if Rs else None,
                    "exp_r": rnd(sum(Rs) / len(Rs), 3) if Rs else None}
    return out


def backtest_all(st):
    res, h = {}, st.get("hist", {})
    try:
        for a in ["BTC", "NVDA"]:
            if h.get(a):
                res[a] = bt_summary(bt_rows([x[1] for x in h[a]]))
        pool = []
        for a in CFG["majors"]:
            if h.get(a):
                pool += bt_rows([x[1] for x in h[a]])
        res["MEME"] = bt_summary(pool)
        res["_t"] = NOW
    except Exception as e:
        print("backtest fout:", e)
    return res


def fomc_effect(st):
    """Meet wat de assets deden op de besluitdagen van de Fed (dagkoersen) en vergelijk met een gewone dag."""
    h = st.get("hist", {})
    groups = {"BTC": (["BTC"], True), "NVDA": (["NVDA"], False), "QQQ": ([CFG["bench"]], False), "MEME": (list(CFG["majors"]), True)}

    def rets(sym, crypto):
        d = {x[0]: x[1] for x in h.get(sym, []) if x[1]}
        keys = sorted(d)
        out = {}
        for i in range(1, len(keys)):
            out[keys[i - 1] if crypto else keys[i]] = d[keys[i]] / d[keys[i - 1]] - 1   # crypto: de reactie op dag D zit in de stap D -> D+1 (koers om 00:00 UTC)
        return out
    rows = [{"d": d} for d in CFG["fomc_hist"]]
    summ = {}
    for g, (syms, crypto) in groups.items():
        per = [rets(x, crypto) for x in syms]
        per = [r for r in per if r]
        if not per:
            continue
        ev, typ = [], []
        for r in per:
            vals = list(r.values())[-250:]
            typ += [abs(x) for x in vals]
            for row in rows:
                if row["d"] in r:
                    row.setdefault("_" + g, []).append(r[row["d"]])
        evabs = []
        for row in rows:
            v = row.pop("_" + g, None)
            if v:
                row[g] = rnd(100 * sum(v) / len(v), 3)
                ev.append(sum(v) / len(v))
                evabs.append(sum(abs(x) for x in v) / len(v))     # gemiddelde absolute beweging (bij memecoins: gemiddeld over de coins)
        if len(ev) >= 3 and typ:
            ts = sorted(typ)
            med = ts[len(ts) // 2]
            summ[g] = {"n": len(ev), "abs": rnd(100 * sum(evabs) / len(evabs), 3), "typ": rnd(100 * med, 3),
                       "up": sum(1 for x in ev if x > 0)}
            summ[g]["ratio"] = rnd(summ[g]["abs"] / summ[g]["typ"], 3) if summ[g]["typ"] else None
    return {"rows": rows, "sum": summ, "t": NOW}


def regime(st, prices):
    votes, why = 0, []
    for sym, nm in (("BTC", "Bitcoin"), (CFG["bench"], "Nasdaq (QQQ)")):
        c = series_for(st.get("hist", {}).get(sym), prices.get(sym))
        s50 = sma(c, 50)
        if not s50:
            why.append(f"{nm}: geen trend-data (historie ontbreekt)")
            continue
        up = c[-1] > s50
        votes += 1 if up else -1
        why.append(f"{nm} {'boven' if up else 'onder'} het 50-daags gemiddelde")
        r7 = ret(c, 7)
        if r7 is not None and r7 < -5:
            votes -= 1; why.append(f"{nm} daalde {r7:.0f}% in 7 dagen")
    lab = "risk-on" if votes >= 2 else "risk-off" if votes <= -2 else "gemengd"
    return {"label": lab, "why": why}


def series_for(hist, price):
    s = [x[1] for x in hist or []]
    last_d = hist[-1][0] if hist else None
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    if price is not None:
        if s and last_d == today:
            s[-1] = price
        elif not s or abs(s[-1] - price) > 1e-12:
            s.append(price)
    return s


def fmtp(p):
    return f"${p:,.0f}" if p >= 100 else f"${p:.4g}"


def days_to(date_s):
    try:
        return (dt.date.fromisoformat(date_s) - dt.date.today()).days
    except Exception:
        return None


def events_for(st, asset):
    out = []
    for e in CFG["events"] + st.get("events_auto", []):
        d = days_to(e["date"])
        grp = "MEME" if asset in CFG["majors"] else asset
        if d is not None and 0 <= d <= 14 and (grp in e.get("assets", []) or asset in e.get("assets", [])):
            out.append({"date": e["date"], "dagen": d, "tekst": e["tekst"], "kb": e.get("kb")})
    return sorted(out, key=lambda x: x["dagen"])


def news_net(st, grp):
    s, n = 0.0, 0
    for x in st.get("news", []):
        i = (x.get("imp") or {}).get(grp)
        if not x.get("ai") or not i:
            continue
        age = (NOW - x["t"]) / 3600
        if age > 24:
            continue
        w = i[0] / 10 * (1 - min(age, 24) / 48)
        s += (1 if i[1] == "positief" else -1 if i[1] == "negatief" else 0) * w
        n += 1
    return (max(-2.0, min(2.0, round(s * 1.5, 1))), n) if n else (None, 0)


RISK = ["Laag", "Middel", "Hoog", "Extreem"]


def build_asset(st, a, price, hist, bench=None, bench_name="", reg=None):
    grp = "MEME" if a in CFG["majors"] else a
    c = series_for(hist, price)
    n = len(c)
    ind = {"n": n, "rsi": rsi(c), "sma20": sma(c, 20), "sma50": sma(c, 50), "sma200": sma(c, 200), "vol": vol_pct(c),
           "r7": ret(c, 7), "r30": ret(c, 30), "hi20": max(c[-20:]) if n >= 5 else None, "lo20": min(c[-20:]) if n >= 5 else None,
           "hi60": max(c[-60:]) if n >= 5 else None, "atr": atr_c(c)}
    vols = [x[1] for x in (st.get("vol", {}).get(a) or [])]
    ind["volr"] = (vols[-2] / (sum(vols[-22:-2]) / 20)) if len(vols) >= 23 and sum(vols[-22:-2]) > 0 else None
    rs = None
    if bench and len(bench) > 8:
        d = 30 if (n > 30 and len(bench) > 30) else 7
        ra, rb = ret(c, d), ret(bench, d)
        if ra is not None and rb is not None:
            rs = ra - rb; ind["rs"] = rs; ind["rs_d"] = d
    why, trend, mom = [], None, None
    if n >= 8 and price:
        t = 0
        if ind["sma50"]:
            up = price > ind["sma50"]; t += 1 if up else -1
            why.append(("Koers boven" if up else "Koers onder") + " het 50-daags gemiddelde")
        if ind["sma200"]:
            up = price > ind["sma200"]; t += 1 if up else -1
            why.append(("Koers boven" if up else "Koers onder") + " het 200-daags gemiddelde")
        if not ind["sma50"]:
            r = ind["r30"] if ind["r30"] is not None else ind["r7"]
            if r is not None:
                t += 1 if r > 3 else -1 if r < -3 else 0
                why.append(f"Korte historie ({n} dagen): rendement {r:+.0f}%, MA50/MA200 nog niet beschikbaar")
        trend = max(-2, min(2, t))
        m = 0
        rv = ind["rsi"]
        if rv is not None:
            if 55 <= rv < 75: m += 1
            elif rv < 45: m -= 1
            if rv >= 75: why.append(f"RSI {rv:.0f}: oververhit, kans op terugval of winstneming")
            elif rv <= 30: why.append(f"RSI {rv:.0f}: oververkocht, bounce mogelijk maar de trend is zwak")
            else: why.append(f"RSI {rv:.0f}")
        if ind["r7"] is not None:
            m += 1 if ind["r7"] > 3 else -1 if ind["r7"] < -3 else 0
        mom = max(-2, min(2, m))
    nv, nn = news_net(st, grp)
    if nv is None:
        why.append("Nog geen AI-beoordeeld nieuws voor dit asset in de laatste 24 uur")
    else:
        why.append(f"Nieuws netto {'positief' if nv > 0.3 else 'negatief' if nv < -0.3 else 'gemengd'} ({nn} berichten, score {nv:+.1f})")
    total = None if trend is None else round(trend + mom + (nv or 0), 1)
    label = "Onvoldoende data" if total is None else ("Sterk opwaarts" if total >= 3 else "Licht opwaarts" if total >= 1
             else "Neutraal" if total > -1 else "Licht neerwaarts" if total > -3 else "Neerwaarts")
    ev = events_for(st, a)
    rl = 0
    if ind["vol"] is not None:
        rl = 0 if ind["vol"] < 1.8 else 1 if ind["vol"] < 3.5 else 2 if ind["vol"] < 6 else 3
        why.append(f"Dagelijkse schommeling ±{ind['vol']:.1f}%")
    if n < 30:
        rl += 1; why.append("Korte koershistorie: schattingen zijn onzeker")
    if ev and ev[0]["dagen"] <= 3:
        rl += 1; why.append(f"Event binnen {ev[0]['dagen']} dag(en): {ev[0]['tekst']}")
    conf = 2 if n >= 200 else 1 if n >= 50 else 0
    if nv is None: conf = max(0, conf - 1)
    lv = calc_levels(price, ind["lo20"], ind["hi20"], ind["hi60"], ind["vol"], ind["atr"])
    if rs is not None:
        why.append(f"Relatieve sterkte t.o.v. {bench_name}: {rs:+.0f} procentpunt over {ind['rs_d']} dagen")
    if ind["volr"] is not None:
        why.append(f"Volume gisteren {ind['volr'] * 100:.0f}% van het 20-daags gemiddelde")
        res_ = lv.get("resistance") if lv else None
        if res_ and price >= res_ * 0.98 and ind["volr"] < 0.8:
            why.append("Dichtbij weerstand zonder extra volume: een doorbraak is dan niet bevestigd")
    fails, hints = [], []
    rr_ = lv.get("rr")
    if total is None: fails.append("te weinig data voor een oordeel")
    else:
        if total < 2:
            fails.append(f"beeld niet sterk genoeg (score {total:+.1f}, nodig +2 of hoger)")
            hints.append("Verandert als de koers boven zijn gemiddelden komt, het momentum aantrekt of er positief, belangrijk nieuws bijkomt.")
        if rr_ is None or rr_ < 2:
            fails.append("verhouding winst/risico onder 2 : 1" + ("" if rr_ is None else f" ({rr_:.1f})"))
            if lv.get("stop") and lv.get("target"):
                p2 = (lv["target"] + 2 * lv["stop"]) / 3
                if lv["stop"] < p2 < price:
                    hints.append(f"Winst/risico bereikt 2 : 1 bij een koers rond {fmtp(p2)} ({(p2 / price - 1) * 100:+.1f}% van nu), als stop en doel gelijk blijven.")
                else:
                    hints.append("Het doel ligt te dicht bij: dit verandert pas als er meer ruimte naar boven (hogere weerstand) komt.")
        if rl >= 2:
            fails.append("risico hoog of extreem")
            hints.append("Verandert pas als de dagelijkse schommeling kleiner wordt of er meer historie is.")
        if ev and ev[0]["dagen"] <= 2:
            fails.append(f"event binnen 2 dagen ({ev[0]['tekst']})")
            hints.append(f"Dit punt vervalt na {ev[0]['date']}.")
        if conf < 1:
            fails.append("te weinig koershistorie of nieuws om het te vertrouwen")
            hints.append("Verandert met meer koershistorie (ANT) of zodra er AI-beoordeeld nieuws is.")
        if reg and reg.get("label") == "risk-off":
            fails.append("marktklimaat is risk-off (BTC en Nasdaq zwak)")
            hints.append("Verandert als Bitcoin en de Nasdaq weer boven hun 50-daags gemiddelde komen.")
        if rs is not None and rs < -10:
            fails.append(f"zwakker dan {bench_name} ({rs:+.0f} procentpunt)")
            hints.append(f"Verandert als dit asset zijn achterstand op {bench_name} inloopt.")
    return {"setup": {"ok": not fails, "fails": fails, "hints": hints}, "name": CFG["names"].get(a, a), "price": rnd(price, 8), "ind": {k: rnd(v, 5) for k, v in ind.items()},
            "spark": [rnd(x, 6) for x in c[-60:]],
            "score": {"trend": trend, "mom": mom, "news": nv, "total": total, "label": label,
                      "risk": RISK[min(3, rl)], "risk_i": min(3, rl), "conf": ["laag", "middel", "hoog"][conf]},
            "why": why, "lv": lv, "events": ev}

# ----------------------------------------------------------------------------------------------
# Nieuws
# ----------------------------------------------------------------------------------------------
KW = {3: ["bitcoin", "btc", "nvidia", "nvda", "anthropic", "memecoin", "meme coin", "dogecoin", "shiba inu", "pepe coin", "bonk", "dogwifhat", "official trump"],
      2: ["trump", "musk", "elon", "truth social"],
      1: ["etf", "sec ", "tariff", "fed ", "rate cut", "rate hike", "ban", "hack", "exploit", "crash", "surge", "soar",
          "plunge", "lawsuit", "approve", "launch", "stablecoin", "quantum"]}
ASSET_KW = {"BTC": ["bitcoin", "btc"], "NVDA": ["nvidia", "nvda"], "ANT": ["anthropic"],
            "MEME": ["memecoin", "meme coin", "dogecoin", "$doge", "shiba", "pepe", "bonk", "dogwifhat", "official trump", "trump coin"]}
ASSETS = ["BTC", "NVDA", "ANT", "MEME"]
KEEP_H = 36


def kw_score(text):
    t = text.lower()
    return min(10, sum(w for w, ks in KW.items() for k in ks if k in t))


def kw_assets(text):
    t = text.lower()
    return [a for a, ks in ASSET_KW.items() if any(k in t for k in ks)]


def norm_title(t):
    return re.sub(r"[^a-z0-9]", "", t.lower())[:60]


def collect_items(st):
    items, nrss = [], 0
    for u in CFG["rss"]:
        try:
            for e in feedparser.parse(u).entries[:25]:
                pp = e.get("published_parsed")
                pub = calendar.timegm(pp) if pp else NOW
                if NOW - pub > 24 * 3600:
                    continue                      # oud nieuws overslaan
                title = re.sub(r"\s+-\s+[^-]{2,40}$", "", e.get("title", ""))   # bronnaam achter de titel weg
                items.append({"id": e.get("id") or e.get("link"), "bron": "nieuws", "titel": title[:200], "pub": pub,
                              "tekst": (e.get("title", "") + ". " + re.sub("<[^>]+>", "", e.get("summary", "")))[:400],
                              "link": e.get("link", "")})
            nrss = nrss + 1
        except Exception as ex:
            print("rss fout:", ex)
    mark("Nieuws (RSS)", nrss > 0, "" if nrss else "geen enkele feed bereikbaar")
    if E("FINNHUB_KEY"):
        d0 = dt.date.today()
        for s in CFG["stocks"]:
            try:
                for e in get("https://finnhub.io/api/v1/company-news",
                             {"symbol": s, "from": str(d0 - dt.timedelta(days=1)), "to": str(d0), "token": E("FINNHUB_KEY")})[:15]:
                    if NOW - e.get("datetime", NOW) > 24 * 3600:
                        continue
                    items.append({"id": f"fh{e['id']}", "bron": f"nieuws ({s})", "titel": e.get("headline", "")[:200], "pub": e.get("datetime", NOW),
                                  "tekst": (e.get("headline", "") + ". " + e.get("summary", ""))[:400], "link": e.get("url", "")})
            except Exception as ex:
                print("finnhub nieuws", s, ex)
    if E("SEC_OFF") != "1":
        okn, err = 0, ""
        hdr = {"User-Agent": CFG["sec_ua"], "Accept-Encoding": "gzip, deflate"}
        ciks = st.setdefault("sec_cik", {})
        try:
            if any(s_ not in ciks for s_ in CFG["stocks"]):
                tk = requests.get("https://www.sec.gov/files/company_tickers.json", headers=hdr, timeout=30)
                tk.raise_for_status()
                for v in tk.json().values():
                    if v.get("ticker") in CFG["stocks"]:
                        ciks[v["ticker"]] = int(v["cik_str"])
        except Exception as ex:
            err = str(ex)[:100]; print("sec tickers", ex)
        for s_ in CFG["stocks"]:
            if s_ not in ciks:
                continue
            try:
                r = requests.get(f"https://data.sec.gov/submissions/CIK{ciks[s_]:010d}.json", headers=hdr, timeout=20)
                r.raise_for_status()
                okn += 1
                rec = r.json().get("filings", {}).get("recent", {})
                for i_, form in enumerate(rec.get("form", [])[:25]):
                    if not form.startswith(CFG["sec_forms"]):
                        continue
                    acc = rec["acceptanceDateTime"][i_]
                    pub = dt.datetime.fromisoformat(acc.replace("Z", "+00:00")).timestamp()
                    if NOW - pub > 24 * 3600:
                        continue
                    nm = CFG["names"][s_]
                    items_txt = rec.get("items", [""] * 30)[i_]
                    desc = rec.get("primaryDocDescription", [""] * 30)[i_]
                    accn = rec["accessionNumber"][i_]
                    link = f"https://www.sec.gov/Archives/edgar/data/{ciks[s_]}/{accn.replace('-', '')}/{rec['primaryDocument'][i_]}"
                    items.append({"id": "sec_" + accn, "bron": f"SEC ({s_})", "titel": f"{nm}: SEC-melding {form} {desc}".strip()[:200], "pub": pub,
                                  "tekst": f"{nm} SEC filing {form}: {desc}. Onderwerpen (items): {items_txt}", "link": link})
            except Exception as ex:
                err = str(ex)[:100]; print("sec", s_, ex)
        if okn:
            mark("SEC EDGAR", True)
        else:
            mark("SEC EDGAR", False, (err or "geen CIK gevonden") + " (controleer sec_ua: naam + e-mailadres)")
    return items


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


def gsyms(g):
    return list(CFG["majors"]) if g == "MEME" else [g]


def bucket(i):
    return "groot" if i >= 7 else "middel" if i >= 5 else "klein"


def grp_ret(p0, prices):
    r = [(prices[k] / v - 1) * 100 for k, v in p0.items() if k in prices and v]
    return sum(r) / len(r) if r else None


def update_nlog(st, prices):
    """Meet na 1 en 24 uur wat de koers deed na elk beoordeeld nieuwsbericht."""
    log = [e for e in st.setdefault("nlog", []) if NOW - e["t"] < 60 * 86400]
    for e in log:
        for key, secs in (("r1", 3600), ("r24", 86400)):
            if key not in e and NOW - e["t"] >= secs:
                if NOW - e["t"] > secs * 2.5:
                    e[key] = None                      # te laat gemeten: telt niet mee
                else:
                    r = grp_ret(e["p0"], prices)
                    if r is not None:
                        e[key] = rnd(r, 4)
    st["nlog"] = log[-500:]


def calib(st):
    acc = {}
    for e in st.get("nlog", []):
        if e.get("r24") is None:
            continue
        k = f"{e['a']}|{bucket(e['i'])}"
        c = acc.setdefault(k, {"n": 0, "abs24": 0.0, "hit_n": 0, "hit": 0, "abs1": 0.0, "n1": 0})
        c["n"] += 1; c["abs24"] += abs(e["r24"])
        if e.get("r1") is not None:
            c["n1"] += 1; c["abs1"] += abs(e["r1"])
        if e["d"] in ("positief", "negatief"):
            c["hit_n"] += 1
            c["hit"] += 1 if (e["r24"] > 0) == (e["d"] == "positief") else 0
    out = {}
    for k, c in acc.items():
        out[k] = {"n": c["n"], "abs24": rnd(c["abs24"] / c["n"], 3), "abs1": rnd(c["abs1"] / c["n1"], 3) if c["n1"] else None,
                  "hit": round(100 * c["hit"] / c["hit_n"]) if c["hit_n"] else None}
    return out


def judge(st, prices=None):
    prices = prices or {}
    st.setdefault("nlog", [])
    backfill = "news" not in st
    if backfill:
        st["news"], st["items"] = [], []
    seen_t = set(st.setdefault("titles", []))
    items = []
    for i in collect_items(st):
        nt = norm_title(i["titel"])
        if i["id"] and i["id"] not in st["items"] and nt not in seen_t:
            items.append(i); seen_t.add(nt)
    st["items"] = (st["items"] + [i["id"] for i in items])[-800:]
    st["titles"] = list(seen_t)[-400:]
    quiet = backfill or not st.get("init")
    for i in items:
        i["kw"] = kw_score(i["tekst"])
    news = {n["id"]: n for n in st["news"]}
    for i in items:
        tags = kw_assets(i["tekst"])
        if tags:
            news[i["id"]] = {"id": i["id"], "t": i["pub"], "bron": i["bron"], "titel": i["titel"], "link": i["link"],
                             "kw": i["kw"], "ai": False, "tags": tags, "imp": {}}
    cand = sorted([i for i in items if i["kw"] >= CFG["kw_prefilter"]], key=lambda i: -i["kw"])[:CFG["max_llm_items"]]
    res = None
    if cand:
        try:
            cal = {k: {"aantal": v["n"], "gem_beweging_24u_pct": v["abs24"], "richting_klopte_pct": v["hit"]} for k, v in calib(st).items() if v["n"] >= 3}
            r = gemini_json(SYSTEM, {"kalibratie": cal, "items": [{"id": i["id"], "bron": i["bron"], "tekst": i["tekst"]} for i in cand]})
            res = {x["id"]: x for x in r} if r else None
        except Exception as e:
            print("AI-beoordeling mislukt:", e)
    for i in cand:
        r = res.get(i["id"]) if res else None
        if not r:
            continue
        imp = norm_imp(r)
        sc = max([v[0] for v in imp.values()] + [0])
        if not imp:
            news.pop(i["id"], None)               # AI ziet geen koppeling: niet tonen
            continue
        n = news.setdefault(i["id"], {"id": i["id"], "t": i["pub"], "bron": i["bron"], "titel": i["titel"], "link": i["link"], "kw": i["kw"], "tags": list(imp)})
        n.update({"ai": True, "score": sc, "imp": imp, "reden": r.get("reden", ""), "zekerheid": r.get("zekerheid", "")})
        h = r.get("historisch") or {}
        if isinstance(h, dict) and h.get("vergelijkbaar") and isinstance(h.get("beweging_pct"), (int, float)):
            n["hist"] = {"tekst": str(h["vergelijkbaar"])[:200], "pct": h["beweging_pct"]}
        if not quiet and NOW - i["pub"] < 2 * 3600 and not n.get("logged"):
            n["logged"] = True
            for a_, v in imp.items():
                p0 = {k: prices[k] for k in gsyms(a_) if k in prices}
                if p0:
                    st["nlog"].append({"t": NOW, "id": i["id"], "a": a_, "i": v[0], "d": v[1], "p0": p0})
        if sc >= CFG["relevance_min"] and not quiet:
            richt = "/".join(sorted({v[1] for v in imp.values() if v[0] >= CFG["relevance_min"]})) or "onzeker"
            alert(st, "item_" + i["id"], "hoog" if sc >= 9 else "middel", f"{', '.join(imp)}: {richt} (score {sc}, {i['bron']})",
                  f"{r.get('reden', '')} Zekerheid: {r.get('zekerheid', '?')}.\n“{i['titel'][:160]}”", i["link"])
    st["news"] = sorted([n for n in news.values() if NOW - n["t"] < KEEP_H * 3600], key=lambda n: -n["t"])[:80]
    update_nlog(st, prices)
    cal = calib(st)
    for n in st["news"]:
        if n.get("ai"):
            n["exp"] = {a_: dict(cal[f"{a_}|{bucket(v[0])}"], bron="gemeten") for a_, v in n["imp"].items()
                        if cal.get(f"{a_}|{bucket(v[0])}", {}).get("n", 0) >= 5}
    st["calib"] = cal

# ----------------------------------------------------------------------------------------------
# Memecoin-radar (nieuwe coins) met verhandelbaarheidscheck
# ----------------------------------------------------------------------------------------------
def meme_risk(liq, age, buys, sells, fdv, info):
    fl, lvl = [], 1
    if liq < 25_000: fl.append("liquiditeit onder $25k"); lvl = 3
    elif liq < 100_000: fl.append("dunne liquiditeit (onder $100k)"); lvl = max(lvl, 2)
    if age is not None and age < 2: fl.append("minder dan 2 uur oud"); lvl = 3
    elif age is not None and age < 24: fl.append("minder dan 24 uur oud"); lvl = max(lvl, 2)
    if buys >= 10 and sells == 0: fl.append("geen verkopen zichtbaar: mogelijk honeypot"); lvl = 3
    if fdv and liq and fdv / liq > 200: fl.append("waarde staat in geen verhouding tot liquiditeit"); lvl = 3
    elif fdv and liq and fdv / liq > 50: fl.append("uitstappen kost veel (waarde ≫ liquiditeit)"); lvl = max(lvl, 2)
    if info is not None and not (info.get("websites") or info.get("socials")): fl.append("geen website of socials"); lvl = max(lvl, 2)
    return lvl, fl


def _f(x):
    try:
        return float(x) if x not in (None, "") else None
    except Exception:
        return None


def _key(chain, addr):
    return f"{chain}|{addr if chain == 'solana' else addr.lower()}"


def gt_pools(net, kind):
    """Nieuwe en trending pools van GeckoTerminal (gratis, zonder sleutel)."""
    d = get(f"https://api.geckoterminal.com/api/v2/networks/{net}/{kind}", {"page": 1})
    chain = "ethereum" if net == "eth" else net
    out = []
    for p in d.get("data", []):
        try:
            a = p["attributes"]
            addr = p["relationships"]["base_token"]["data"]["id"].split("_", 1)[1]
            tx = (a.get("transactions") or {}).get("h1") or {}
            pc, vol = a.get("price_change_percentage") or {}, a.get("volume_usd") or {}
            cr = a.get("pool_created_at")
            age = (NOW - dt.datetime.fromisoformat(cr.replace("Z", "+00:00")).timestamp()) / 3600 if cr else None
            sym = (a.get("name") or "?").split(" / ")[0]
            out.append({"key": _key(chain, addr), "sym": sym, "name": sym, "chain": chain, "addr": addr, "price": _f(a.get("base_token_price_usd")),
                        "liq": _f(a.get("reserve_in_usd")) or 0, "fdv": _f(a.get("fdv_usd")), "age_h": age, "h1": _f(pc.get("h1")), "h6": _f(pc.get("h6")),
                        "h24": _f(pc.get("h24")), "vol1h": _f(vol.get("h1")), "vol6h": _f(vol.get("h6")), "buys": tx.get("buys", 0) or 0,
                        "sells": tx.get("sells", 0) or 0, "url": f"https://www.geckoterminal.com/{net}/pools/{a.get('address')}", "info": None})
        except Exception:
            continue
    return out


def ds_pair_row(p):
    pc, vol = p.get("priceChange") or {}, p.get("volume") or {}
    tx = ((p.get("txns") or {}).get("h1")) or {}
    addr = p["baseToken"]["address"]
    return {"key": _key(p["chainId"], addr), "sym": p["baseToken"]["symbol"], "name": p["baseToken"]["name"], "chain": p["chainId"], "addr": addr,
            "price": _f(p.get("priceUsd")), "liq": (p.get("liquidity") or {}).get("usd") or 0, "fdv": p.get("fdv"),
            "age_h": (NOW * 1000 - p["pairCreatedAt"]) / 3.6e6 if p.get("pairCreatedAt") else None, "h1": pc.get("h1"), "h6": pc.get("h6"), "h24": pc.get("h24"),
            "vol1h": vol.get("h1"), "vol6h": vol.get("h6"), "buys": tx.get("buys", 0), "sells": tx.get("sells", 0), "url": p.get("url"),
            "info": p.get("info") or {}}


def ds_tokens(chain, addrs):
    best = {}
    for i in range(0, len(addrs), 30):
        for p in get(f"https://api.dexscreener.com/tokens/v1/{chain}/{','.join(addrs[i:i + 30])}") or []:
            r = ds_pair_row(p)
            if r["key"] not in best or r["liq"] > best[r["key"]]["liq"]:
                best[r["key"]] = r
    return best


def nc_fase(c):
    """Eenvoudige fase-indeling van een gevolgde nieuwe coin (regels, geen voorspelling)."""
    L = c.get("last") or {}
    p, pk = L.get("price"), c.get("pk")
    if not p or not pk:
        return "onbekend"
    dd = (p / pk - 1) * 100
    if dd < -60 or (c.get("liq0") and L.get("liq", 0) < 0.4 * c["liq0"]):
        return "ingestort"
    h1, age = L.get("h1") or 0, L.get("age_h")
    if age is not None and age < 3 and h1 > 150:
        return "oververhit"
    v1, v6 = L.get("vol1h") or 0, L.get("vol6h") or 0
    acc = v6 > 0 and v1 > (v6 / 6) * 1.3
    bs = (L.get("buys") or 0) / max(1, L.get("sells") or 0)
    if h1 > 15 and acc and bs > 1.2 and dd > -25:
        return "vroeg momentum"
    if dd > -30 and p >= c["p0"]:
        return "houdt stand"
    return "afkoelend"


FASE_RANK = {"vroeg momentum": 0, "houdt stand": 1, "oververhit": 2, "afkoelend": 3, "ingestort": 4, "onbekend": 5}


def new_coin_scan(st):
    rows = {}
    combos = [(n, k) for n in CFG["gt_networks"] for k in ("new_pools", "trending_pools")]
    start = (NOW // 300) % len(combos)
    gt_ok, gt_err = 0, ""
    for n_, k_ in [combos[(start + x) % len(combos)] for x in range(3)]:      # 3 aanroepen per run: elke combinatie komt zo binnen ~10-15 min aan bod
        try:
            for r in gt_pools(n_, k_):
                rows[r["key"]] = r if r["key"] not in rows or r["liq"] > rows[r["key"]]["liq"] else rows[r["key"]]
            gt_ok += 1
        except requests.HTTPError as e:
            gt_err = str(e)[:100]; print("geckoterminal", n_, k_, e)
            if e.response is not None and e.response.status_code == 429:
                break                                  # gedeeld IP-adres zit tegen de limiet aan: niet doorduwen
        except Exception as e:
            gt_err = str(e)[:100]; print("geckoterminal", n_, k_, e)
        time.sleep(3)
    mark("Nieuwe memecoins (GeckoTerminal)", True if gt_ok == 3 else (False if gt_ok == 0 else True), gt_err if gt_ok < 3 else "")
    cand = {}
    for u in ("https://api.dexscreener.com/token-boosts/top/v1", "https://api.dexscreener.com/token-profiles/latest/v1"):
        try:
            for t in get(u) or []:
                cand[(t["chainId"], t["tokenAddress"])] = 1
        except Exception as e:
            print("dexscreener fout:", e)
    mark("Memecoin-radar (DexScreener)", len(cand) > 0, "" if cand else "geen data ontvangen")
    by = {}
    for ch, a in list(cand)[:90]:
        by.setdefault(ch, []).append(a)
    for ch, addrs in by.items():
        try:
            for k, r in ds_tokens(ch, addrs).items():
                if k not in rows or r["info"] is not None and rows[k].get("info") is None:
                    old = rows.get(k)
                    rows[k] = r if not old or r["liq"] >= old["liq"] else {**old, "info": r["info"]}
        except Exception as e:
            print("pairs fout:", e)
    nc = st.setdefault("nc", {})
    done = st.setdefault("nc_done", [])
    for k, r in rows.items():
        if r["price"] is None or r["age_h"] is None or r["age_h"] > CFG["nc_max_age_h"] or r["liq"] < CFG["nc_min_liq"]:
            continue
        lvl, fl = meme_risk(r["liq"], r["age_h"], r["buys"], r["sells"], r["fdv"], r["info"])
        c = nc.get(k)
        if not c:
            c = nc[k] = {"sym": r["sym"], "name": r["name"], "chain": r["chain"], "addr": r["addr"], "t0": NOW, "p0": r["price"], "pk": r["price"],
                         "liq0": r["liq"], "snaps": []}
        c["last"] = {**{x: r[x] for x in ("price", "liq", "fdv", "age_h", "h1", "h6", "h24", "vol1h", "vol6h", "buys", "sells", "url")}, "risk": lvl, "flags": fl}
        c["seen"] = NOW
    # gevolgde coins die niet in deze scan zaten: ververs via DexScreener
    stale = [(c["chain"], c["addr"]) for c in nc.values() if NOW - c.get("seen", 0) > 600 and NOW - c["t0"] < 7 * 86400]
    byc = {}
    for ch, ad in stale[:60]:
        byc.setdefault(ch, []).append(ad)
    for ch, addrs in byc.items():
        try:
            for k, r in ds_tokens(ch, addrs).items():
                c = nc.get(k)
                if c and r["price"]:
                    lvl, fl = meme_risk(r["liq"], r["age_h"], r["buys"], r["sells"], r["fdv"], r["info"])
                    c["last"] = {**{x: r[x] for x in ("price", "liq", "fdv", "age_h", "h1", "h6", "h24", "vol1h", "vol6h", "buys", "sells", "url")}, "risk": lvl, "flags": fl}
                    c["seen"] = NOW
        except Exception as e:
            print("ververs coins:", e)
    # snapshots, piek, 24-uurs-uitkomst en opruimen
    for k in list(nc):
        c = nc[k]; L = c.get("last") or {}
        pr = L.get("price")
        if pr and NOW - c.get("seen", 0) < 3600:
            c["pk"] = max(c["pk"], pr)
            if not c["snaps"] or NOW - c["snaps"][-1][0] >= 1500:
                c["snaps"] = (c["snaps"] + [[NOW, pr, L.get("liq"), L.get("vol1h"), L.get("h1")]])[-96:]
            if "r24" not in c and NOW - c["t0"] >= 24 * 3600:
                c["r24"] = rnd((pr / c["p0"] - 1) * 100, 4)
        if NOW - c["t0"] > 7 * 86400:
            done.append({"r24": c.get("r24"), "pkx": rnd(c["pk"] / c["p0"], 4), "end": rnd(((L.get("price") or 0) / c["p0"] - 1) * 100, 4)})
            del nc[k]
    st["nc_done"] = done[-400:]
    if len(nc) > 90:
        for k in sorted(nc, key=lambda k: nc[k]["t0"])[:len(nc) - 90]:
            del nc[k]
    # lijst voor het dashboard
    out, hidden_n, m = [], 0, CFG["nc_alert"]
    for k, c in nc.items():
        L = c.get("last") or {}
        if NOW - c.get("seen", 0) > 3 * 3600 or (L.get("liq") or 0) < CFG["nc_min_liq"]:
            continue
        if L.get("risk", 1) >= 3:
            hidden_n += 1; continue
        fase = nc_fase(c)
        row = {"key": k, "sym": c["sym"], "chain": c["chain"], "url": L.get("url"), "age_h": rnd(L.get("age_h"), 3), "found_h": rnd((NOW - c["t0"]) / 3600, 3),
               "price": rnd(L.get("price"), 5), "since": rnd((L["price"] / c["p0"] - 1) * 100, 4) if L.get("price") else None,
               "dd": rnd((L["price"] / c["pk"] - 1) * 100, 4) if L.get("price") else None, "h1": L.get("h1"), "h24": L.get("h24"), "liq": L.get("liq"),
               "vol1h": L.get("vol1h"), "bs": rnd((L.get("buys") or 0) / max(1, L.get("sells") or 0), 3), "risk": L.get("risk"), "flags": L.get("flags", []),
               "fase": fase, "spark": [rnd(x[1], 5) for x in c["snaps"][-40:]]}
        out.append(row)
        if fase == "vroeg momentum" and L.get("risk", 3) <= 2 and (L.get("liq") or 0) >= m["min_liq"] and (L.get("vol1h") or 0) >= m["min_vol_h1"] and st.get("init"):
            alert(st, f"nc_{k}", "hoog", f"Nieuwe memecoin met vroeg momentum: {c['sym']} ({c['chain']})",
                  f"{(L.get('h1') or 0):+.0f}% in 1 uur, liquiditeit ${L['liq']:,.0f}, volume 1u ${(L.get('vol1h') or 0):,.0f}, {L.get('age_h') or 0:.0f} uur oud. "
                  "Vaak pump-and-dump: dit is geen koopsignaal.", L.get("url") or "")
    out.sort(key=lambda r: (FASE_RANK.get(r["fase"], 9), -(r["h1"] or 0)))
    # basisstatistiek uit eigen metingen
    r24 = [c["r24"] for c in nc.values() if c.get("r24") is not None] + [d["r24"] for d in done if d.get("r24") is not None]
    pkx = [rnd(c["pk"] / c["p0"], 4) for c in nc.values() if "r24" in c] + [d["pkx"] for d in done if d.get("r24") is not None]
    stats = {"n": len(r24), "tracked": len(nc)}
    if r24:
        sr = sorted(r24)
        stats.update({"med24": rnd(sr[len(sr) // 2], 3), "down50": round(100 * sum(1 for x in r24 if x <= -50) / len(r24)),
                      "up100": round(100 * sum(1 for x in pkx if x >= 2) / len(pkx)) if pkx else None,
                      "up": round(100 * sum(1 for x in r24 if x > 0) / len(r24))})
    return {"list": out[:12], "hidden_n": hidden_n, "stats": stats}

# ----------------------------------------------------------------------------------------------
# AI-onderzoek (trader-prompt)
# ----------------------------------------------------------------------------------------------
def research(st, assets):
    packet = {}
    for a, x in assets.items():
        g = "MEME" if a in CFG["majors"] else a
        nw = [{"titel": n["titel"][:120], "impact": n["imp"].get(g), "reden": n.get("reden", "")}
              for n in st.get("news", []) if n.get("ai") and g in n["imp"] and NOW - n["t"] < 86400][:4]
        packet[a] = {"naam": x["name"], "koers": x["price"], "indicatoren": {k: v for k, v in x["ind"].items() if k != "n" and v is not None},
                     "historie_dagen": x["ind"]["n"], "score": x["score"], "niveaus": x["lv"], "nieuws": nw, "events": x["events"], "waarom": x["why"]}
    packet["_markt"] = st.get("market", {})
    try:
        r = gemini_json(RESEARCH, packet)
        if r:
            r["t"] = NOW
            return r
    except Exception as e:
        print("onderzoek mislukt:", e)
    return None

# ----------------------------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------------------------
def main():
    st = load_state()
    for k, v in (("init", False), ("seen", {}), ("items", []), ("log", []), ("px", {}), ("hist", {}), ("label", {})):
        st.setdefault(k, v)
    out = {"updated": NOW}
    pc, ps = px_crypto(), px_stocks()
    # snapshots voor 1-uurs en 24-uurs verandering
    for a, p in pc.items():
        st["px"][a] = [x for x in st["px"].get(a, []) if NOW - x[0] < 26 * 3600] + [[NOW, p]]
    prices = {**pc, **{k: v["price"] for k, v in ps.items()}}
    try:
        judge(st, prices)
    except Exception as e:
        print("nieuws fout:", e)
    slow = NOW - st.get("slow_t", 0) > CFG["slow_h"] * 3600
    if slow:
        try:
            slow_fetch(st)
        except Exception as e:
            print("slow fout:", e)
    prices = {**pc, **{k: v["price"] for k, v in ps.items()}}
    reg = regime(st, prices)
    st.setdefault("market", {})["regime"] = reg
    assets = {}
    for a in ["BTC", *CFG["stocks"], *CFG["majors"]]:
        if prices.get(a) is None:
            continue
        bsym = CFG["bench"] if a in ("BTC", *CFG["stocks"]) else "BTC"
        bc = series_for(st["hist"].get(bsym), prices.get(bsym)) if st["hist"].get(bsym) else None
        x = build_asset(st, a, prices[a], st["hist"].get(a), bc, "Nasdaq (QQQ)" if bsym == CFG["bench"] else "Bitcoin", reg)
        snaps = st["px"].get(a, [])
        old1 = [s for s in snaps if NOW - s[0] >= 3000]
        old24 = [s for s in snaps if NOW - s[0] >= 23 * 3600]
        x["ch1h"] = rnd((prices[a] / old1[-1][1] - 1) * 100, 4) if old1 else None
        if a in ps:
            x["ch24h"], x["ch24h_src"] = rnd(ps[a]["ch24h"], 4), "t.o.v. vorige slot"
        elif old24:
            x["ch24h"], x["ch24h_src"] = rnd((prices[a] / old24[-1][1] - 1) * 100, 4), "24 uur"
        else:
            h = [v for d, v in st["hist"].get(a, []) if d < dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")]
            x["ch24h"], x["ch24h_src"] = (rnd((prices[a] / h[-1] - 1) * 100, 4), "t.o.v. gisteren 00:00 UTC") if h else (None, "")
        assets[a] = x
    if slow or "research" not in st:
        r = research(st, assets) if assets else None
        if r:
            st["research"] = r
    rs = st.get("research") or {}
    for a, x in assets.items():
        x["research"] = (rs.get("assets") or {}).get(a)
    # MEME-rij: beste grote memecoin
    majors = [a for a in CFG["majors"] if a in assets]
    cand = [a for a in majors if assets[a]["score"]["total"] is not None]
    best = sorted(cand or majors, key=lambda a: (-(assets[a]["score"]["total"] or -99), assets[a]["score"]["risk_i"]))
    rank_keys = [a for a in ["BTC", *CFG["stocks"]] if a in assets] + (["MEME"] if best else [])
    rows = []
    for k in rank_keys:
        src = best[0] if k == "MEME" else k
        rows.append({"key": k, "src": src})
    rows.sort(key=lambda r: (-(assets[r["src"]]["score"]["total"] if assets[r["src"]]["score"]["total"] is not None else -99),
                             assets[r["src"]]["score"]["risk_i"]))
    # label-verandering melden
    for r in rows:
        lab = assets[r["src"]]["score"]["label"]
        prev = st["label"].get(r["key"])
        st["label"][r["key"]] = lab
        if prev and prev != lab and lab != "Onvoldoende data" and prev != "Onvoldoende data" and st["init"]:
            alert(st, f"label_{r['key']}", "middel", f"{r['key']}: beeld verandert van {prev.lower()} naar {lab.lower()}",
                  f"Trend, momentum en nieuws samen. Risico nu: {assets[r['src']]['score']['risk'].lower()}.")
    # track record: leg dagelijks het oordeel vast en meet later wat de koers deed
    today_s = time.strftime("%Y-%m-%d")
    sig = st.setdefault("sig", [])
    for r in rows:
        x = assets[r["src"]]
        if x["score"]["total"] is not None and not any(g["d"] == today_s and g["k"] == r["key"] for g in sig):
            sig.append({"d": today_s, "t": NOW, "k": r["key"], "src": r["src"], "tot": x["score"]["total"], "p": x["price"], "ok": x["setup"]["ok"]})
    for g in sig:
        pr = prices.get(g["src"])
        for dd in (1, 3, 7):
            if pr and g["p"] and f"r{dd}" not in g and NOW - g["t"] >= dd * 86400:
                g[f"r{dd}"] = rnd((pr / g["p"] - 1) * 100, 4)
    st["sig"] = sig = sig[-240:]
    def summ(f):
        v = [g["r3"] for g in sig if "r3" in g and f(g)]
        return {"n": len(v), "avg": rnd(sum(v) / len(v), 3) if v else None, "up": round(100 * sum(1 for y in v if y > 0) / len(v)) if v else None}
    track = {"all": summ(lambda g: True), "bull": summ(lambda g: g["tot"] >= 1), "bear": summ(lambda g: g["tot"] <= -1), "setup": summ(lambda g: g["ok"]),
             "since": sig[0]["d"] if sig else None}
    # niveau-meldingen: doorbraak boven weerstand of breuk onder steun (alleen bij een echte kruising)
    lastp = st.setdefault("lastp", {})
    for a in ["BTC", *CFG["stocks"]]:
        x = assets.get(a)
        if not x:
            continue
        pr, prev, lv = prices[a], lastp.get(a), x["lv"] or {}
        if prev and st["init"]:
            if lv.get("resistance") and prev <= lv["resistance"] < pr:
                alert(st, f"lvl_{a}_up_{today_s}", "middel", f"{a}: doorbraak boven weerstand {fmtp(lv['resistance'])}",
                      f"Nu {fmtp(pr)}. Volume gisteren: {'%.0f%%' % (x['ind']['volr'] * 100) if x['ind'].get('volr') else 'onbekend'} van het gemiddelde. Een doorbraak zonder volume faalt vaker.")
            if lv.get("support") and prev >= lv["support"] > pr:
                alert(st, f"lvl_{a}_dn_{today_s}", "hoog", f"{a}: steun {fmtp(lv['support'])} gebroken", f"Nu {fmtp(pr)}. Je ongeldig-niveau ligt op {fmtp(lv['stop'])}.")
        lastp[a] = pr
    # prijsmeldingen
    for a in ["BTC"]:
        x = assets.get(a)
        if x and x["ch1h"] is not None and abs(x["ch1h"]) >= CFG["btc_move_pct_1h"]:
            alert(st, f"btc_move_{'up' if x['ch1h'] > 0 else 'down'}", "hoog", f"Bitcoin {x['ch1h']:+.1f}% in ~1 uur",
                  f"Nu ${x['price']:,.0f}.")
    for s in CFG["stocks"]:
        x = assets.get(s)
        if x and x["ch24h"] is not None and abs(x["ch24h"]) >= CFG["stock_move_pct"]:
            alert(st, f"stock_{s}_{time.strftime('%Y%m%d')}", "middel", f"{s} {x['ch24h']:+.1f}% vandaag", f"Nu ${x['price']:.2f}.")
    for a, pz in CFG["positions"].items():
        pr = prices.get(a)
        if pr and pz.get("stop") and pr <= pz["stop"]:
            alert(st, f"pos_stop_{a}", "hoog", f"{a}: je stop is geraakt", f"Koers {fmtp(pr)} ligt op of onder je stop {fmtp(pz['stop'])}.")
        if pr and pz.get("target") and pr >= pz["target"]:
            alert(st, f"pos_tgt_{a}", "middel", f"{a}: je doel is bereikt", f"Koers {fmtp(pr)} op of boven je doel {fmtp(pz['target'])}.")
    try:
        ncd = new_coin_scan(st)
    except Exception as e:
        print("nieuwe-coin-scan fout:", e); ncd = {"list": [], "hidden_n": 0, "stats": {}}
    evs = []
    for e in CFG["events"] + st.get("events_auto", []):
        d = days_to(e["date"])
        if d is not None and 0 <= d <= 21:
            evs.append({"date": e["date"], "dagen": d, "tekst": e["tekst"], "kb": e.get("kb"), "assets": e.get("assets", [])})
    hs = st.setdefault("health", {})
    for k, (state, msg) in HEALTH.items():
        old = hs.get(k, {})
        hs[k] = {"ok": state, "err": msg, "t": NOW if state else old.get("t")}
    health = hs
    out.update({"market": st.get("market", {}), "assets": assets, "rank": rows, "majors": majors, "nc": ncd,
                "events": sorted(evs, key=lambda e: e["dagen"]), "news": st.get("news", []), "log": st["log"],
                "track": track, "calib": st.get("calib", {}), "backtest": st.get("bt", {}), "fomcfx": st.get("fomcfx"), "health": health, "research_t": rs.get("t"), "markt": rs.get("markt"), "correlatie": rs.get("correlatie")})
    st["init"] = True
    st["seen"] = {k: v for k, v in st["seen"].items() if NOW - v < 86400 * 3}
    DATA_F.parent.mkdir(exist_ok=True)
    DATA_F.write_text(json.dumps(out, ensure_ascii=False))
    STATE_F.write_text(json.dumps(st, ensure_ascii=False))


if __name__ == "__main__":
    main()
