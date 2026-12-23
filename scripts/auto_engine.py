import os
import csv
import io
import json
import datetime
import requests

ODDS_API_KEY = os.getenv("ODDS_API_KEY") or "c8f2ff4c0a9d031a5ea7310149936e98"
TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN") or "8922109226:AAGCEVmDNyCf2DMLhnOi1Mh2hYLp5WdV_tc"
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID") or "867372590"
DATA_FILE = "data.json"

MATCHES_CSV_URL = "https://raw.githubusercontent.com/edreinoso/Club-Football-Match-Data-2000-2025/main/data/Matches.csv"

LEAGUE_CODE_MAP = {
    "soccer_turkey_super_league": "T1",
    "soccer_epl": "E0",
    "soccer_efl_champ": "E1",
    "soccer_england_league1": "E2",
    "soccer_england_league2": "E3",
    "soccer_spain_la_liga": "SP1",
    "soccer_spain_segunda_division": "SP2",
    "soccer_italy_serie_a": "I1",
    "soccer_italy_serie_b": "I2",
    "soccer_germany_bundesliga": "D1",
    "soccer_germany_bundesliga2": "D2",
    "soccer_france_ligue_one": "F1",
    "soccer_france_ligue_two": "F2",
    "soccer_netherlands_eredivisie": "N1",
    "soccer_portugal_primeira_liga": "P1",
    "soccer_belgium_first_div": "B1",
    "soccer_greece_super_league": "G1",
    "soccer_spl": "SC0",
    "soccer_austria_bundesliga": "AUT",
    "soccer_switzerland_superleague": "SWZ",
    "soccer_denmark_superliga": "DNK",
    "soccer_sweden_allsvenskan": "SWE",
    "soccer_norway_eliteserien": "NOR",
    "soccer_poland_ekstraklasa": "POL",
    "soccer_brazil_campeonato": "BRA",
    "soccer_argentina_primera_division": "ARG",
    "soccer_usa_mls": "USA",
    "soccer_mexico_ligamx": "MEX",
    "soccer_japan_j_league": "JPN",
}

# Bugün (23 Aralık) bülteni dar olabileceği için esnek eşikler
HOURS_AHEAD = 36
TOLERANCE = 0.10
MIN_MATCHED = 2
MIN_TURNAROUND_PCT = 3.0
MIN_PLUS6_PCT = 6.0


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


def fetch_todays_matches():
    """Sadece TEK 1 API isteğiyle (upcoming) bugünkü tüm futbol maçlarını çeker."""
    url = "https://api.the-odds-api.com/v4/sports/upcoming/odds/"
    params = {
        "apiKey": ODDS_API_KEY,
        "regions": "eu",
        "markets": "h2h",
        "oddsFormat": "decimal",
    }
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    cutoff_utc = now_utc + datetime.timedelta(hours=HOURS_AHEAD)
    upcoming = []

    res = requests.get(url, params=params, timeout=20)
    remaining = res.headers.get("x-requests-remaining", "?")
    print(f"API Durum: {res.status_code} | Kalan Kota: {remaining}")

    if res.status_code != 200:
        return [], f"API Hatası ({res.status_code}): {res.text[:200]}"

    events = res.json()
    for ev in events:
        sport_key = ev.get("sport_key", "")
        if not sport_key.startswith("soccer_"):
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

        ct_tsi = ct_utc + datetime.timedelta(hours=3)
        upcoming.append({
            "sport_key": sport_key,
            "div_code": LEAGUE_CODE_MAP.get(sport_key, ""),
            "league": ev.get("sport_title", sport_key),
            "home": home,
            "away": away,
            "match": f"{home} - {away}",
            "time": ct_tsi.strftime("%d.%m %H:%M"),
            "odds_1": round(oh, 2),
            "odds_x": round(od, 2),
            "odds_2": round(oa, 2),
        })

    print(f"Bugünkü bültenden {len(upcoming)} futbol maçı çekildi.")
    return upcoming, f"Kalan API Kotası: {remaining}"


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
    return surprises


def send_telegram_message(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    max_len = 3800
    parts = [text[i:i + max_len] for i in range(0, len(text), max_len)] if len(text) > max_len else [text]
    for part in parts:
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": part,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        requests.post(url, json=payload, timeout=15)


def build_telegram_report(today_str, api_note, total_scanned, surprises):
    lines = [
        "╔════════════════════════╗",
        "  💣 <b>BUGÜNKÜ SÜRPRİZ TARAMASI</b> 💣",
        f"  📅 <b>{today_str}</b>",
        f"  🔍 Taranan Güncel Maç: <b>{total_scanned}</b>",
        f"  🎯 Sürpriz Adayı: <b>{len(surprises)}</b>",
        f"  ℹ️ <i>{api_note}</i>",
        "╚════════════════════════╝\n",
    ]

    if not surprises:
        lines.append("Bugünkü bültende kriterleri geçen sürpriz eşleşme bulunamadı.")
        return "\n".join(lines)

    for s in surprises[:15]:
        lines.append(f"💥 <b>{s['match']}</b>")
        lines.append(f"🏆 <i>{s['league']}</i> | ⏰ {s['time']}")
        lines.append(f"📊 Oranlar: <code>{s['odds_1']} / {s['odds_x']} / {s['odds_2']}</code>")
        lines.append(f"🚨 <b>Sinyal:</b> {' + '.join(s['tags'])}")
        lines.append(f"📈 <b>2000-2025 Eşleşme ({s['total_matched']} Maç):</b>")
        if s["same_league_count"] > 0:
            lines.append(f"   ├ ⭐ <b>AYNI LİGDEN EŞLEŞME: {s['same_league_count']} Maç!</b>")
        lines.append(f"   ├ 1/2: {s['donus_12']} | 2/1: {s['donus_21']} (Toplam %{s['donus_pct']})")
        lines.append(f"   ├ +6 Gol: {s['plus6']} maç (%{s['plus6_pct']})")
        if s["avg_corners"] is not None:
            lines.append(f"   └ Ort. Korner: {s['avg_corners']}")
        lines.append("🧬 <b>Eşleşen Maçlar (Tarih Sıralı):</b>")
        for smp in s["samples"]:
            lines.append(f"   ▫️ <i>{smp}</i>")
        lines.append("───────────────────────\n")

    return "\n".join(lines)


def main():
    now_tsi = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)
    today_str = now_tsi.strftime("%d.%m.%Y %H:%M")

    upcoming, api_note = fetch_todays_matches()
    if not upcoming and "API Hatası" in api_note:
        send_telegram_message(f"⚠️ <b>OptaOdds Uyarı ({today_str})</b>\n{api_note}")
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

    msg = build_telegram_report(today_str, api_note, len(upcoming), surprises)
    send_telegram_message(msg)


if __name__ == "__main__":
    main()
