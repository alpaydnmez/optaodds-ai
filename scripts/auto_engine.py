import os
import csv
import io
import json
import html
import datetime
import requests

ODDS_API_KEY = os.getenv("ODDS_API_KEY") or "c8f2ff4c0a9d031a5ea7310149936e98"
TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN") or "8922109226:AAGCEVmDNyCf2DMLhnOi1Mh2hYLp5WdV_tc"
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID") or "867372590"
DATA_FILE = "data.json"

MATCHES_CSV_URL = "https://raw.githubusercontent.com/edreinoso/Club-Football-Match-Data-2000-2025/main/data/Matches.csv"

LEAGUE_CODE_MAP = {
    "soccer_epl": "E0",
    "soccer_efl_champ": "E1",
    "soccer_england_league1": "E2",
    "soccer_england_league2": "E3",
    "soccer_spl": "SC0",
    "soccer_turkey_super_league": "T1",
    "soccer_italy_serie_a": "I1",
    "soccer_italy_serie_b": "I2",
    "soccer_belgium_first_div": "B1",
    "soccer_spain_la_liga": "SP1",
    "soccer_spain_segunda_division": "SP2",
    "soccer_germany_bundesliga": "D1",
    "soccer_germany_bundesliga2": "D2",
    "soccer_france_ligue_one": "F1",
    "soccer_france_ligue_two": "F2",
    "soccer_netherlands_eredivisie": "N1",
    "soccer_portugal_primeira_liga": "P1",
    "soccer_greece_super_league": "G1",
    "soccer_austria_bundesliga": "AUT",
    "soccer_switzerland_superleague": "SWZ",
    "soccer_denmark_superliga": "DNK",
    "soccer_sweden_allsvenskan": "SWE",
    "soccer_norway_eliteserien": "NOR",
    "soccer_poland_ekstraklasa": "POL",
    "soccer_australia_aleague": "AUS",
    "soccer_brazil_campeonato": "BRA",
    "soccer_argentina_primera_division": "ARG",
    "soccer_usa_mls": "USA",
    "soccer_mexico_ligamx": "MEX",
    "soccer_japan_j_league": "JPN",
}

HOURS_AHEAD = 36
MAX_LEAGUES = 25
TOLERANCE = 0.08
MIN_MATCHED = 3
MIN_TURNAROUND_PCT = 3.5
MIN_PLUS6_PCT = 7.0


def download_history():
    print("Matches.csv indiriliyor...")
    records = []
    res = requests.get(MATCHES_CSV_URL, timeout=60)
    res.raise_for_status()
    reader = csv.DictReader(io.StringIO(res.text))
    res_map = {"H": "1", "D": "X", "A": "2"}

    for row in reader:
        try:
            h = float(row.get("OddHome") or 0)
            d = float(row.get("OddDraw") or 0)
            a = float(row.get("OddAway") or 0)
            if h <= 1.0 or d <= 1.0 or a <= 1.0:
                continue
            hg = int(float(row.get("FTHome", -1)))
            ag = int(float(row.get("FTAway", -1)))
            if hg < 0 or ag < 0:
                continue

            ht_raw = row.get("HTResult", "")
            ft_raw = row.get("FTResult", "")
            ht_ft_tr = f"{res_map.get(ht_raw, '-')}/{res_map.get(ft_raw, '-')}"

            hc = row.get("HomeCorners", "")
            ac = row.get("AwayCorners", "")
            corners = None
            if hc != "" and ac != "":
                try:
                    corners = int(float(hc)) + int(float(ac))
                except ValueError:
                    corners = None

            records.append({
                "date": row.get("MatchDate", ""),
                "league": row.get("Division", ""),
                "home": row.get("HomeTeam", ""),
                "away": row.get("AwayTeam", ""),
                "score": f"{hg}-{ag}",
                "tg": hg + ag,
                "h": round(h, 2),
                "d": round(d, 2),
                "a": round(a, 2),
                "ht_ft": ht_ft_tr,
                "corners": corners,
            })
        except Exception:
            continue

    records.sort(key=lambda x: x["date"], reverse=True)
    print(f"Toplam {len(records)} geçmiş maç yüklendi.")
    return records


def get_active_soccer_leagues():
    url = "https://api.the-odds-api.com/v4/sports/"
    res = requests.get(url, params={"apiKey": ODDS_API_KEY}, timeout=15)
    if res.status_code != 200:
        return [], f"API Hatası ({res.status_code}): {res.text[:150]}"

    sports = res.json()
    soccer_active = [
        (s["key"], s["title"])
        for s in sports
        if s.get("group") == "Soccer" and s.get("active") and not s.get("has_outrights")
    ]

    priority = [item for item in soccer_active if item[0] in LEAGUE_CODE_MAP]
    others = [item for item in soccer_active if item[0] not in LEAGUE_CODE_MAP]
    ordered = (priority + others)[:MAX_LEAGUES]
    print(f"Toplam {len(soccer_active)} aktif futbol ligi bulundu, {len(ordered)} tanesi taranacak.")
    return ordered, ""


def fetch_todays_matches():
    leagues, err = get_active_soccer_leagues()
    if err:
        return [], err

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    cutoff_utc = now_utc + datetime.timedelta(hours=HOURS_AHEAD)
    upcoming = []
    seen_ids = set()
    remaining_quota = "?"

    for sport_key, league_label in leagues:
        url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/"
        params = {
            "apiKey": ODDS_API_KEY,
            "regions": "eu",
            "markets": "h2h",
            "oddsFormat": "decimal",
        }
        try:
            res = requests.get(url, params=params, timeout=15)
            if "x-requests-remaining" in res.headers:
                remaining_quota = res.headers["x-requests-remaining"]
            if res.status_code in (401, 429):
                return upcoming, f"API Kota/Yetki Hatası ({res.status_code})"
            if res.status_code != 200:
                continue

            events = res.json()
            for ev in events:
                ev_id = ev.get("id")
                if ev_id in seen_ids:
                    continue
                ct_str = ev.get("commence_time", "")
                if not ct_str:
                    continue
                ct_utc = datetime.datetime.fromisoformat(ct_str.replace("Z", "+00:00"))
                if ct_utc < now_utc - datetime.timedelta(minutes=15) or ct_utc > cutoff_utc:
                    continue

                home = ev.get("home_team", "")
                away = ev.get("away_team", "")
                bookmakers = ev.get("bookmakers", [])
                if not bookmakers:
                    continue

                oh = od = oa = None
                for bm in bookmakers:
                    for mkt in bm.get("markets", []):
                        if mkt.get("key") == "h2h":
                            for out in mkt.get("outcomes", []):
                                name = out.get("name")
                                price = out.get("price")
                                if name == home:
                                    oh = float(price)
                                elif name == away:
                                    oa = float(price)
                                elif name == "Draw":
                                    od = float(price)
                            break
                    if oh and od and oa:
                        break

                if not (oh and od and oa):
                    continue

                seen_ids.add(ev_id)
                ct_tsi = ct_utc + datetime.timedelta(hours=3)
                upcoming.append({
                    "sport_key": sport_key,
                    "div_code": LEAGUE_CODE_MAP.get(sport_key, ""),
                    "league": league_label,
                    "home": home,
                    "away": away,
                    "match": f"{home} - {away}",
                    "time": ct_tsi.strftime("%d.%m %H:%M"),
                    "odds_1": round(oh, 2),
                    "odds_x": round(od, 2),
                    "odds_2": round(oa, 2),
                })
        except Exception:
            continue

    print(f"Güncel bültenden toplam {len(upcoming)} futbol maçı çekildi. Kalan Kota: {remaining_quota}")
    return upcoming, f"Taranan Lig: {len(leagues)} | Kalan Kota: {remaining_quota}"


def analyze_surprises(upcoming, records):
    surprises = []
    for m in upcoming:
        h, d, a = m["odds_1"], m["odds_x"], m["odds_2"]
        div_code = m["div_code"]

        matched = [
            r for r in records
            if abs(r["h"] - h) <= TOLERANCE
            and abs(r["d"] - d) <= TOLERANCE
            and abs(r["a"] - a) <= TOLERANCE
        ]
        tot = len(matched)
        if tot < MIN_MATCHED:
            continue

        donus_12 = sum(1 for r in matched if r["ht_ft"] == "1/2")
        donus_21 = sum(1 for r in matched if r["ht_ft"] == "2/1")
        donus_tot = donus_12 + donus_21
        donus_pct = round((donus_tot / tot) * 100, 1)

        plus6 = sum(1 for r in matched if r["tg"] >= 6)
        plus6_pct = round((plus6 / tot) * 100, 1)

        same_league_count = sum(1 for r in matched if div_code and r["league"] == div_code)
        c_vals = [r["corners"] for r in matched if r["corners"] is not None]
        avg_corners = round(sum(c_vals) / len(c_vals), 2) if c_vals else None

        tags = []
        if donus_pct >= MIN_TURNAROUND_PCT:
            tags.append(f"İY/MS Dönüş (%{donus_pct})")
        if plus6_pct >= MIN_PLUS6_PCT:
            tags.append(f"+6 Gol (%{plus6_pct})")

        if not tags:
            continue

        def sample_priority(r):
            is_same = 1 if (div_code and r["league"] == div_code) else 0
            is_event = 1 if (r["ht_ft"] in ("1/2", "2/1") or r["tg"] >= 6) else 0
            return (is_same, is_event, r["date"])

        ordered_samples = sorted(matched, key=sample_priority, reverse=True)[:5]
        formatted_samples = []
        for r in ordered_samples:
            same_tag = "⭐ [AYNI LİG] " if (div_code and r["league"] == div_code) else ""
            ev_tag = ""
            if r["ht_ft"] in ("1/2", "2/1"):
                ev_tag += f" 🔥{r['ht_ft']}"
            if r["tg"] >= 6:
                ev_tag += " ⚡+6"
            formatted_samples.append(
                f"{same_tag}{r['date']} | {r['league']} | {r['home']} {r['score']} {r['away']} (İY/MS: {r['ht_ft']}){ev_tag}"
            )

        surprises.append({
            **m,
            "tags": tags,
            "total_matched": tot,
            "same_league_count": same_league_count,
            "donus_12": donus_12,
            "donus_21": donus_21,
            "donus_pct": donus_pct,
            "plus6": plus6,
            "plus6_pct": plus6_pct,
            "avg_corners": avg_corners,
            "samples": formatted_samples,
        })

    surprises.sort(
        key=lambda x: (1 if x["same_league_count"] > 0 else 0, x["donus_pct"] + x["plus6_pct"]),
        reverse=True
    )
    print(f"Kriterleri geçen sürpriz adayı sayısı: {len(surprises)}")
    return surprises


def send_telegram_messages(blocks):
    """Blokları HTML etiketlerini bozmadan 3500 karakterlik paketler halinde gönderir."""
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    chunks = []
    current = ""

    for b in blocks:
        if len(current) + len(b) + 2 > 3500:
            if current:
                chunks.append(current)
            current = b
        else:
            current = f"{current}\n{b}" if current else b
    if current:
        chunks.append(current)

    for idx, part in enumerate(chunks, start=1):
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": part,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        try:
            resp = requests.post(url, json=payload, timeout=15)
            print(f"Telegram Paket {idx}/{len(chunks)} -> HTTP {resp.status_code}")
            if resp.status_code != 200:
                print(f"Telegram Hata Detayı: {resp.text}")
        except Exception as e:
            print(f"Telegram Bağlantı Hatası: {e}")


def build_telegram_blocks(today_str, api_note, total_scanned, surprises):
    header = "\n".join([
        "╔════════════════════════╗",
        "  💣 <b>GÜNCEL SÜRPRİZ TARAMASI</b> 💣",
        f"  📅 <b>{html.escape(today_str)}</b>",
        f"  🔍 Taranan Güncel Maç: <b>{total_scanned}</b>",
        f"  🎯 Sürpriz Adayı: <b>{len(surprises)}</b>",
        f"  ℹ️ <i>{html.escape(api_note)}</i>",
        "╚════════════════════════╝",
    ])

    if not surprises:
        return [header + "\n\nÖnümüzdeki 36 saatteki bültende kriterleri geçen sürpriz eşleşme bulunamadı."]

    blocks = [header]
    for s in surprises[:15]:
        m_lines = [
            f"💥 <b>{html.escape(s['match'])}</b>",
            f"🏆 <i>{html.escape(s['league'])}</i> | ⏰ {html.escape(s['time'])}",
            f"📊 Oranlar: <code>{s['odds_1']} / {s['odds_x']} / {s['odds_2']}</code>",
            f"🚨 <b>Sinyal:</b> {html.escape(' + '.join(s['tags']))}",
            f"📈 <b>2000-2025 Eşleşme ({s['total_matched']} Maç):</b>",
        ]
        if s["same_league_count"] > 0:
            m_lines.append(f"   ├ ⭐ <b>AYNI LİGDEN EŞLEŞME: {s['same_league_count']} Maç!</b>")
        m_lines.append(f"   ├ 1/2: {s['donus_12']} | 2/1: {s['donus_21']} (Toplam %{s['donus_pct']})")
        m_lines.append(f"   ├ +6 Gol: {s['plus6']} maç (%{s['plus6_pct']})")
        if s["avg_corners"] is not None:
            m_lines.append(f"   └ Ort. Korner: {s['avg_corners']}")
        m_lines.append("🧬 <b>Eşleşen Maçlar (Tarih Sıralı):</b>")
        for smp in s["samples"]:
            m_lines.append(f"   ▫️ <i>{html.escape(smp)}</i>")
        m_lines.append("───────────────────────")
        blocks.append("\n".join(m_lines))

    return blocks


def main():
    now_tsi = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)
    today_str = now_tsi.strftime("%d.%m.%Y %H:%M")

    upcoming, api_note = fetch_todays_matches()
    if not upcoming and "API" in api_note and "Hatası" in api_note:
        send_telegram_messages([f"⚠️ <b>OptaOdds Uyarı ({html.escape(today_str)})</b>\n{html.escape(api_note)}"])
        return

    records = download_history()
    surprises = analyze_surprises(upcoming, records)

    output = {
        "current_date": today_str,
        "total_scanned": len(upcoming),
        "surprise_picks": surprises,
    }
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    blocks = build_telegram_blocks(today_str, api_note, len(upcoming), surprises)
    send_telegram_messages(blocks)


if __name__ == "__main__":
    main()
