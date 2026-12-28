"""Generate the static Pages valuation snapshot for QQQ, VOO, DIA, and 10Y index PE."""
import html
import json
import math
import re
import sys
import time
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

try:
    from factset import factset_weekly_brief, forward_pe_from_brief, load_archive
except ImportError:  # pragma: no cover
    from scripts.factset import factset_weekly_brief, forward_pe_from_brief, load_archive

ROOT = Path(__file__).resolve().parents[1]
CN = timezone(timedelta(hours=8))

INVESCO_QQQ_API = (
    "https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/46090E103"
    "?idType=cusip&productType=ETF&variationType=fundCharacteristics&expand=nav"
)
INVESCO_QQQ_URL = (
    "https://www.invesco.com/us/en/financial-products/etfs/invesco-qqq-trust-series-1.html"
)
VANGUARD_VOO_ADVISORS = (
    "https://advisors.vanguard.com/investments/products/voo/vanguard-sp-500-etf"
)
VANGUARD_VOO_INVESTOR = (
    "https://investor.vanguard.com/investment-products/etfs/profile/voo"
)
SSGA_DIA_URL = (
    "https://www.ssga.com/us/en/intermediary/etfs/"
    "state-street-spdr-dow-jones-industrial-average-etf-trust-dia"
)
WORLDPERATIO_DOW_URL = "https://worldperatio.com/index/dow-jones/"
FACTSET_EARNINGS_INSIGHT = "https://advantage.factset.com/earningsinsight"
DANJUAN_PE_HISTORY = (
    "https://danjuanfunds.com/djapi/index_eva/pe_history/{code}?day=all"
)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "Chrome/126.0.0.0 Safari/537.36"
)


def download_text(url, *, accept="application/json,text/html,*/*"):
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=15) as response:
                return response.read(5_000_000).decode("utf-8-sig")
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def download_bytes(url, *, accept="application/pdf,*/*"):
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=20) as response:
                return response.geturl(), response.read(10_000_000)
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def download_json(url):
    return json.loads(download_text(url, accept="application/json"))


def parse_ratio(value, *, low=1.0, high=500.0):
    if isinstance(value, bool) or value is None:
        raise ValueError("Missing ratio")
    text = str(value).strip()
    if text.endswith(("x", "X")):
        text = text[:-1].strip()
    if not text:
        raise ValueError("Empty ratio")
    number = float(text)
    if not math.isfinite(number) or not (low <= number <= high):
        raise ValueError(f"Ratio out of range: {number}")
    return round(number, 2)


def parse_iso_date(value):
    if not isinstance(value, str):
        raise ValueError("Invalid date type")
    text = value.strip()
    for pattern, fmt in (
        (r"\d{4}-\d{2}-\d{2}", "%Y-%m-%d"),
        (r"\d{2}/\d{2}/\d{4}", "%m/%d/%Y"),
    ):
        if re.fullmatch(pattern, text):
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
    raise ValueError(f"Unrecognised date: {value!r}")


def _parse_english_date(value):
    if not isinstance(value, str):
        raise ValueError("Invalid date type")
    text = re.sub(r"\s+", " ", value.replace(",", " ")).strip()
    for fmt in ("%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ValueError(f"Unrecognised English date: {value!r}")


def invesco_qqq(data):
    if data.get("cusip") != "46090E103":
        raise ValueError("Unexpected CUSIP for QQQ")
    as_of = parse_iso_date(data["effectiveDate"])
    result = {
        "ticker": "QQQ",
        "source": "Invesco",
        "url": INVESCO_QQQ_URL,
        "asOf": as_of,
        "pe": parse_ratio(data["priceToEarningsRatio"]),
    }
    if data.get("forwardPriceToEarningsRatio") is not None:
        fwd = parse_ratio(data["forwardPriceToEarningsRatio"])
        result["forwardPe"] = fwd
        result["forward"] = {
            "value": fwd,
            "asOf": as_of,
            "source": "Invesco",
            "basis": "QQQ",
            "url": INVESCO_QQQ_URL,
        }
    if data.get("priceToBookRatio") is not None:
        result["pb"] = parse_ratio(data["priceToBookRatio"], low=0.1, high=100.0)
    return result


def vanguard_voo_advisors(page_html):
    stats_match = re.search(
        r"window\.__PORTFOLIO_STATISTICS__\s*=\s*(\{.*?\});", page_html, re.S
    )
    fund_match = re.search(
        r"window\.__FUNDAMENTALS_DATA__\s*=\s*(\{.*?\});", page_html, re.S
    )
    if not stats_match or not fund_match:
        raise ValueError("Vanguard advisors embedded JSON not found")
    stats = json.loads(stats_match.group(1))
    fund = json.loads(fund_match.group(1))
    as_of = parse_iso_date(stats["effectiveDate"])
    result = {
        "ticker": "VOO",
        "source": "Vanguard",
        "url": VANGUARD_VOO_ADVISORS,
        "asOf": as_of,
        "pe": parse_ratio(fund["peRatio"]["value"]),
    }
    pb_val = (fund.get("pbRatio") or {}).get("value")
    if pb_val is not None:
        result["pb"] = parse_ratio(pb_val, low=0.1, high=100.0)
    return result


def vanguard_voo_investor(page_html):
    text = html.unescape(page_html)
    pe_match = re.search(r'"priceEarningsRatio"\s*:\s*"([^"]+)"', text)
    date_match = re.search(r'"priceEarningsRatioDate"\s*:\s*"([^"]+)"', text)
    if not pe_match or not date_match:
        raise ValueError("Vanguard investor PE fields not found")
    result = {
        "ticker": "VOO",
        "source": "Vanguard",
        "url": VANGUARD_VOO_INVESTOR,
        "asOf": parse_iso_date(date_match.group(1)),
        "pe": parse_ratio(pe_match.group(1)),
    }
    pb_match = re.search(r'"priceBookRatio"\s*:\s*"([^"]+)"', text)
    if pb_match:
        try:
            result["pb"] = parse_ratio(pb_match.group(1), low=0.1, high=100.0)
        except ValueError:
            pass
    return result


def _extract_pdf_page1_text(pdf_bytes):
    streams = re.findall(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.S)
    out = []
    seen = 0
    for st in streams:
        try:
            dec = zlib.decompress(st)
        except zlib.error:
            continue
        if b"BT" not in dec or (b"Tj" not in dec and b"TJ" not in dec):
            continue
        seen += 1
        s = dec.decode("latin1")
        last_y = None
        for blk in re.findall(r"BT\b(.*?)\bET", s, re.S):
            y_match = re.search(r"(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+Tm", blk)
            y = round(float(y_match.group(2)), 1) if y_match else last_y
            buf = []
            for m in re.finditer(
                r"\((?:\\.|[^\\()])*\)\s*Tj|\[(?:[^\[\]]|\((?:\\.|[^\\()])*\))*\]\s*TJ",
                blk,
            ):
                for lit in re.findall(r"\(((?:\\.|[^\\()])*)\)", m.group(0)):
                    buf.append(lit)
            chunk = re.sub(r"\\([()\\])", r"\1", "".join(buf))
            if not chunk:
                continue
            if last_y is not None and y is not None and abs(y - last_y) > 2:
                out.append("\n")
            out.append(chunk)
            if y is not None:
                last_y = y
        if seen >= 2:
            break
    return "".join(out)


def factset_sp500_forward_pe(pdf_bytes, final_url=""):
    flat = re.sub(r"\s+", " ", _extract_pdf_page1_text(pdf_bytes)).strip()
    m_date = re.search(
        r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+20\d\d",
        flat,
    )
    if m_date:
        as_of = datetime.strptime(m_date.group(0), "%B %d, %Y").strftime("%Y-%m-%d")
    else:
        m_file = re.search(r"EarningsInsight_(\d{2})(\d{2})(\d{2})\.pdf", final_url)
        if not m_file:
            raise ValueError("FactSet Earnings Insight date not found")
        as_of = datetime.strptime(
            f"20{m_file.group(3)}-{m_file.group(1)}-{m_file.group(2)}", "%Y-%m-%d"
        ).strftime("%Y-%m-%d")

    m_full = re.search(
        r"Valuation:\s*The forward 12-month P/E ratio for the S&P 500 is\s*(\d+(?:\.\d+)?)"
        r"(?:\s*\([^)]*\))?\.?\s*This P/E ratio is\s+(?:above|below|equal to)\s+the 5-year average\s*\((\d+(?:\.\d+)?)\)"
        r"\s*(?:and|but)\s+(?:above|below|equal to)\s+the 10-year average\s*\((\d+(?:\.\d+)?)\)",
        flat,
        re.I,
    )
    m_val = (
        m_full
        or re.search(
            r"Valuation:\s*The forward 12-month P/E ratio for the S&P 500 is\s*(\d+(?:\.\d+)?)",
            flat,
            re.I,
        )
    )
    if not m_val:
        raise ValueError("FactSet S&P 500 forward P/E not found")

    result = {
        "value": parse_ratio(m_val.group(1)),
        "asOf": as_of,
        "source": "FactSet",
        "basis": "S&P 500",
        "url": FACTSET_EARNINGS_INSIGHT,
    }
    if m_full:
        result["avg5y"] = parse_ratio(m_full.group(2))
        result["avg10y"] = parse_ratio(m_full.group(3))
    return result


def danjuan_history(data):
    if data.get("result_code") != 0:
        raise ValueError("Danjuan API returned error")
    raw_points = (data.get("data") or {}).get("index_eva_pe_growths")
    if not isinstance(raw_points, list):
        raise ValueError("Missing index_eva_pe_growths")
    by_date = {}
    for item in raw_points:
        if not isinstance(item, dict):
            continue
        ts = item.get("ts")
        if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
            continue
        date = datetime.fromtimestamp(ts / 1000, tz=CN).strftime("%Y-%m-%d")
        try:
            pe = parse_ratio(item.get("pe"))
        except ValueError:
            continue
        by_date[date] = pe
    rows = [[d, p] for d, p in sorted(by_date.items())]
    if len(rows) < 50:
        raise ValueError(f"Too few Danjuan PE history points: {len(rows)}")
    return {
        "source": "蛋卷基金",
        "asOf": rows[-1][0],
        "pe": rows[-1][1],
        "series": rows,
    }


def _ssga_section(page_html, title):
    m_sec = re.search(
        rf"<h2[^>]*>\s*{re.escape(title)}\b(.*?)</table>",
        page_html,
        re.S | re.I,
    )
    if not m_sec:
        return None, {}
    blk = m_sec.group(1)
    m_date = re.search(r"as\s+of\s+([A-Za-z]{3,9}\s+\d{1,2},?\s+20\d\d)", blk, re.I)
    as_of = _parse_english_date(m_date.group(1)) if m_date else None
    rows = {}
    for row_html in re.findall(r"<tr[^>]*>(.*?)</tr>", blk, re.S):
        m_th = re.search(r"<th[^>]*>(.*?)</th>", row_html, re.S)
        m_td = re.search(r"<td[^>]*>(.*?)</td>", row_html, re.S)
        if not m_th or not m_td:
            continue
        th_clean = re.sub(
            r'<span[^>]*class="[^"]*\binfo\b[^"]*"[^>]*>.*?</span>',
            " ",
            m_th.group(1),
            flags=re.S | re.I,
        )
        label = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", th_clean))).strip()
        val = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m_td.group(1)))).strip()
        if label:
            rows[label] = val
    return as_of, rows


def ssga_dia(page_html):
    if "dow jones industrial average" not in page_html.lower():
        raise ValueError("Unexpected page content for DIA")
    fund_date, fund_rows = _ssga_section(page_html, "Fund Characteristics")
    idx_date, idx_rows = _ssga_section(page_html, "Index Characteristics")
    if "Price/Earnings" in fund_rows:
        pe_raw = fund_rows["Price/Earnings"]
        as_of = fund_date or idx_date
    elif "Price/Earnings" in idx_rows:
        pe_raw = idx_rows["Price/Earnings"]
        as_of = idx_date or fund_date
    else:
        raise ValueError("DIA Price/Earnings not found")
    if not as_of:
        raise ValueError("DIA as-of date not found")

    result = {
        "ticker": "DIA",
        "source": "State Street",
        "url": SSGA_DIA_URL,
        "asOf": as_of,
        "pe": parse_ratio(pe_raw),
    }
    fwd_raw = fund_rows.get("Price/Earnings Ratio FY1") or idx_rows.get(
        "Price/Earnings Ratio FY1"
    )
    if fwd_raw is not None:
        fwd = parse_ratio(fwd_raw)
        result["forwardPe"] = fwd
        result["forward"] = {
            "value": fwd,
            "asOf": fund_date or idx_date or as_of,
            "source": "State Street",
            "basis": "DIA",
            "url": SSGA_DIA_URL,
        }
    pb_raw = fund_rows.get("Price/Book Ratio") or idx_rows.get("Price/Book Ratio")
    if pb_raw is not None:
        try:
            result["pb"] = parse_ratio(pb_raw, low=0.1, high=100.0)
        except ValueError:
            pass
    return result


def worldperatio_dow_history(page_html):
    if "dow jones" not in page_html.lower():
        raise ValueError("Unexpected page content for WorldPERatio Dow Jones")
    m_arr = re.search(r"detailPE_data\s*=\s*(\[\[.*?\]\s*,?\s*\])", page_html, re.S)
    if not m_arr:
        raise ValueError("Missing detailPE_data in WorldPERatio page")
    by_date = {}
    for y, mo, d, val in re.findall(
        r"\[Date\.UTC\(\s*(\d{4})\s*,\s*(\d{1,2})\s*,\s*(\d{1,2})\s*\)\s*,\s*([0-9.]+)\s*\]",
        m_arr.group(1),
    ):
        try:
            dt = datetime(int(y), int(mo) + 1, int(d)).strftime("%Y-%m-%d")
            pe = parse_ratio(val)
        except ValueError:
            continue
        by_date[dt] = pe
    rows = [[d, p] for d, p in sorted(by_date.items())]
    if not rows:
        raise ValueError("No valid WorldPERatio Dow PE points parsed")

    plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page_html))
    m_calc = re.search(r"calculated on\s+(\d{1,2}\s+[A-Za-z]+\s+20\d\d)", plain, re.I)
    if m_calc:
        try:
            calc_date = _parse_english_date(m_calc.group(1))
            if calc_date[:7] == rows[-1][0][:7] and calc_date >= rows[-1][0]:
                rows[-1][0] = calc_date
        except ValueError:
            pass

    cutoff = f"{int(rows[-1][0][:4]) - 10}-01-01"
    rows = [r for r in rows if r[0] >= cutoff]
    if len(rows) < 60:
        raise ValueError(f"Too few WorldPERatio Dow PE history points: {len(rows)}")
    return {
        "source": "WorldPERatio",
        "basis": "DIA/道指口径",
        "asOf": rows[-1][0],
        "pe": rows[-1][1],
        "series": rows,
    }


def _fetch_voo():
    try:
        return vanguard_voo_advisors(download_text(VANGUARD_VOO_ADVISORS))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as advisors_exc:
        print(f"::warning::Vanguard advisors VOO: {advisors_exc}", file=sys.stderr)
        return vanguard_voo_investor(download_text(VANGUARD_VOO_INVESTOR))


def collect(previous=None, *, factset_reports=None, factset_out=None):
    prev_etf = previous.get("etf") if isinstance(previous, dict) and isinstance(previous.get("etf"), dict) else {}
    prev_hist = previous.get("history") if isinstance(previous, dict) and isinstance(previous.get("history"), dict) else {}

    etf = {}
    history = {}
    fresh_count = 0

    tasks = [
        ("etf", "ndx", "Invesco QQQ", lambda: invesco_qqq(download_json(INVESCO_QQQ_API))),
        ("etf", "sp", "Vanguard VOO", _fetch_voo),
        ("etf", "dow", "State Street DIA", lambda: ssga_dia(download_text(SSGA_DIA_URL))),
        ("history", "ndx", "Danjuan NDX", lambda: danjuan_history(download_json(DANJUAN_PE_HISTORY.format(code="NDX")))),
        ("history", "sp", "Danjuan SP500", lambda: danjuan_history(download_json(DANJUAN_PE_HISTORY.format(code="SP500")))),
        ("history", "dow", "WorldPERatio Dow", lambda: worldperatio_dow_history(download_text(WORLDPERATIO_DOW_URL))),
    ]

    for group, key, label, loader in tasks:
        target = etf if group == "etf" else history
        fallback = prev_etf if group == "etf" else prev_hist
        try:
            target[key] = loader()
            fresh_count += 1
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            print(f"::warning::{label}: {exc}", file=sys.stderr)
            if isinstance(fallback.get(key), dict):
                target[key] = dict(fallback[key])

    loaded_fwd = None
    if isinstance(factset_reports, list) and factset_reports:
        last_exc = None
        for report in factset_reports:
            try:
                loaded_fwd = forward_pe_from_brief(report)
                break
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                last_exc = exc
        if loaded_fwd is None and last_exc is not None:
            print(f"::warning::FactSet archive Forward PE: {last_exc}", file=sys.stderr)

    if loaded_fwd is not None:
        fresh_count += 1
        sp_entry = dict(etf.get("sp") or {})
        if not sp_entry:
            sp_entry = {"ticker": "VOO", "source": "Vanguard", "url": VANGUARD_VOO_ADVISORS}
        sp_entry["forward"] = loaded_fwd
        etf["sp"] = sp_entry
    else:
        try:
            final_url, pdf_bytes = download_bytes(FACTSET_EARNINGS_INSIGHT)
            fwd_sp = factset_sp500_forward_pe(pdf_bytes, final_url)
            fresh_count += 1
            sp_entry = dict(etf.get("sp") or {})
            if not sp_entry:
                sp_entry = {"ticker": "VOO", "source": "Vanguard", "url": VANGUARD_VOO_ADVISORS}
            sp_entry["forward"] = fwd_sp
            etf["sp"] = sp_entry
            if isinstance(factset_out, dict):
                try:
                    factset_out["brief"] = factset_weekly_brief(pdf_bytes, final_url)
                except (ValueError, KeyError, TypeError, AttributeError, zlib.error) as brief_exc:
                    print(f"::warning::FactSet weekly brief: {brief_exc}", file=sys.stderr)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, zlib.error) as exc:
            print(f"::warning::FactSet S&P 500 Forward PE: {exc}", file=sys.stderr)
            prev_fwd = (prev_etf.get("sp") or {}).get("forward")
            if isinstance(prev_fwd, dict):
                sp_entry = dict(etf.get("sp") or {})
                if sp_entry:
                    sp_entry["forward"] = dict(prev_fwd)
                    etf["sp"] = sp_entry

    return {"etf": etf, "history": history}, fresh_count


def main():
    output = ROOT / "data" / "valuation.json"
    factset_output = ROOT / "data" / "factset.json"
    previous = None
    if output.exists():
        try:
            loaded = json.loads(output.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                previous = loaded
        except (OSError, ValueError):
            previous = None

    factset_reports = load_archive(factset_output) if factset_output.exists() else []
    payload, fresh_count = collect(previous, factset_reports=factset_reports or None)
    now_iso = datetime.now(CN).isoformat(timespec="seconds")

    if fresh_count == 0:
        if previous:
            print("::warning::No fresh valuation data; keeping previous snapshot.", file=sys.stderr)
            return 0
        raise SystemExit("No valuation data available.")

    snapshot = {
        "asOf": now_iso,
        **payload,
    }
    output.parent.mkdir(exist_ok=True)
    tmp = output.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    tmp.replace(output)
    counts = {k: len(v.get("series", [])) for k, v in snapshot["history"].items()}
    fwds = {k: (v.get("forward") or {}).get("value") for k, v in snapshot["etf"].items()}
    print(f"Updated {output}: etf={list(snapshot['etf'].keys())}, forward={fwds}, history={counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
