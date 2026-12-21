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

# The Odds API'den çekilecek güncel futbol ligleri
ACTIVE_SPORTS = [
    ("soccer_turkey_super_league", "Türkiye Süper Lig"),
    ("soccer_epl", "İngiltere Premier"),
    ("soccer_efl_champ", "İngiltere Championship"),
    ("soccer_spain_la_liga", "İspanya La Liga"),
    ("soccer_italy_serie_a", "İtalya Serie A"),
    ("soccer_germany_bundesliga", "Almanya Bundesliga"),
    ("soccer_france_ligue_one", "Fransa Ligue 1"),
    ("soccer_netherlands_eredivisie", "Hollanda Eredivisie"),
    ("soccer_portugal_primeira_liga", "Portekiz Liga"),
]

# Sürpriz eşikleri
TOLERANCE = 0.08          # Geçmiş oran eşleşme toleransı
MIN_MATCHED = 5           # En az kaç geçmiş eşleşme olsun (0 olanlar elenir)
MIN_TURNAROUND_PCT = 4.0  # 1/2 veya 2/1 dönüş yüzdesi eşiği
MIN_PLUS6_PCT = 8.0       # +6 gol yüzdesi eşiği


def download_history():
    print("Matches.csv indiriliyor (2000-2025 arşivi)...")
    records = []
    res = requests.get(MATCHES_CSV_URL, timeout=60)
    res.raise_for_status()
    reader = csv.DictReader(io.StringIO(res.text))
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
            ht_res = row.get("HTResult", "")
            ft_res = row.get("FTResult", "")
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
                "ht_ft": f"{ht_res}/{ft_res}",
                "corners": corners,
            })
        except Exception:
            continue
    records.sort(key=lambda x: x["date"], reverse=True)
    print(f"Toplam {len(records)} geçmiş maç yüklendi.")
    return records


def fetch_todays_matches():
    """The Odds API üzerinden önümüzdeki 24-36 saatteki güncel maçları ve 1/X/2 oranlarını çeker."""
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    cutoff_utc = now_utc + datetime.timedelta(hours=36)
    upcoming = []

    for sport_key, league_label in ACTIVE_SPORTS:
        url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/"
        params = {
            "apiKey": ODDS_API_KEY,
            "regions": "eu",
            "markets": "h2h",
            "oddsFormat": "decimal",
        }
        try:
            res = requests.get(url, params=params, timeout=15)
            if res.status_code != 200:
                print(f"[{league_label}] API yanıtı: {res.status_code}")
                continue
            events = res.json()
            for ev in events:
                ct_str = ev.get("commence_time", "")
                if not ct_str:
                    continue
                ct_utc = datetime.datetime.fromisoformat(ct_str.replace("Z", "+00:00"))
                # Geçmiş maçları veya 36 saatten uzak maçları atla
                if ct_utc < now_utc - datetime.timedelta(minutes=15) or ct_utc > cutoff_utc:
                    continue

                home = ev.get("home_team", "")
                away = ev.get("away_team", "")
                bookmakers = ev.get("bookmakers", [])
                if not bookmakers:
                    continue

                # İlk uygun Avrupa bahis bürosundan 1-X-2 al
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
                    "league": league_label,
                    "home": home,
                    "away": away,
                    "match": f"{home} - {away}",
                    "time": ct_tsi.strftime("%d.%m %H:%M"),
                    "odds_1": round(oh, 2),
                    "odds_x": round(od, 2),
                    "odds_2": round(oa, 2),
                })
        except Exception as e:
            print(f"[{league_label}] Çekme hatası: {e}")

    print(f"Güncel bültenden {len(upcoming)} maç çekildi.")
    return upcoming


def analyze_surprises(upcoming, records):
    surprises = []
    for m in upcoming:
        h, d, a = m["odds_1"], m["odds_x"], m["odds_2"]
        matched = [
            r for r in records
            if abs(r["h"] - h) <= TOLERANCE
            and abs(r["d"] - d) <= TOLERANCE
            and abs(r["a"] - a) <= TOLERANCE
        ]
        tot = len(matched)
        if tot < MIN_MATCHED:
            continue

        donus_12 = sum(1 for r in matched if r["ht_ft"] == "H/A")
        donus_21 = sum(1 for r in matched if r["ht_ft"] == "A/H")
        donus_tot = donus_12 + donus_21
        donus_pct = round((donus_tot / tot) * 100, 1)

        plus6 = sum(1 for r in matched if r["tg"] >= 6)
        plus6_pct = round((plus6 / tot) * 100, 1)

        c_vals = [r["corners"] for r in matched if r["corners"] is not None]
        avg_corners = round(sum(c_vals) / len(c_vals), 2) if c_vals else None

        # Sadece sürpriz sinyali verenleri al
        tags = []
        if donus_pct >= MIN_TURNAROUND_PCT:
            tags.append(f"İY/MS Dönüş (%{donus_pct})")
        if plus6_pct >= MIN_PLUS6_PCT:
            tags.append(f"+6 Gol (%{plus6_pct})")

        if not tags:
            continue

        surprises.append({
            **m,
            "tags": tags,
            "total_matched": tot,
            "donus_12": donus_12,
            "donus_21": donus_21,
            "donus_pct": donus_pct,
            "plus6": plus6,
            "plus6_pct": plus6_pct,
            "avg_corners": avg_corners,
            "samples": [
                f"{r['date']} {r['league']}: {r['home']} {r['score']} {r['away']} ({r['ht_ft']})"
                for r in matched[:3]
            ],
        })

    # Dönüş + +6 gol yüzdesine göre en güçlü sürprizleri en üste al
    surprises.sort(key=lambda x: (x["donus_pct"] + x["plus6_pct"]), reverse=True)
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
        resp = requests.post(url, json=payload, timeout=15)
        print(f"Telegram API Yanıtı: {resp.status_code}")
        if resp.status_code != 200:
            print(resp.text)


def build_telegram_report(today_str, total_scanned, surprises):
    lines = [
        "╔════════════════════════╗",
        "  💣 <b>GÜNCEL SÜRPRİZ TARAMASI</b> 💣",
        f"  📅 <b>{today_str}</b>",
        f"  🔍 Taranan Güncel Maç: <b>{total_scanned}</b>",
        f"  🎯 Sürpriz Adayı: <b>{len(surprises)}</b>",
        "╚════════════════════════╝\n",
    ]

    if not surprises:
        lines.append("Bugünkü güncel bültende kriterleri (İY/MS dönüş veya +6 gol) geçen sürpriz eşleşme bulunamadı.")
        return "\n".join(lines)

    for s in surprises[:12]:
        lines.append(f"💥 <b>{s['match']}</b>")
        lines.append(f"🏆 <i>{s['league']}</i> | ⏰ {s['time']}")
        lines.append(f"📊 Oranlar: <code>{s['odds_1']} / {s['odds_x']} / {s['odds_2']}</code>")
        lines.append(f"🚨 <b>Sinyal:</b> {' + '.join(s['tags'])}")
        lines.append(f"📈 <b>2000-2025 Eşleşme ({s['total_matched']} Maç):</b>")
        lines.append(f"   ├ 1/2: {s['donus_12']} | 2/1: {s['donus_21']} (Toplam %{s['donus_pct']})")
        lines.append(f"   ├ +6 Gol: {s['plus6']} maç (%{s['plus6_pct']})")
        if s["avg_corners"] is not None:
            lines.append(f"   └ Ort. Korner: {s['avg_corners']}")
        for smp in s["samples"]:
            lines.append(f"   ▫️ <i>{smp}</i>")
        lines.append("───────────────────────\n")

    return "\n".join(lines)


def main():
    now_tsi = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)
    today_str = now_tsi.strftime("%d.%m.%Y %H:%M")

    upcoming = fetch_todays_matches()
    records = download_history()
    surprises = analyze_surprises(upcoming, records)

    # data.json'u sadece güncel sürpriz sonuçlarıyla güncelle
    output = {
        "current_date": today_str,
        "total_scanned": len(upcoming),
        "surprise_picks": surprises,
    }
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    msg = build_telegram_report(today_str, len(upcoming), surprises)
    send_telegram_message(msg)
    print(f"Tamamlandı: {len(surprises)} sürpriz adayı Telegram'a gönderildi.")


if __name__ == "__main__":
    main()
