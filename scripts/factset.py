"""Parse the weekly FactSet Earnings Insight PDF into a structured JSON brief."""
from datetime import datetime
import re
import zlib

FACTSET_EARNINGS_INSIGHT = "https://advantage.factset.com/earningsinsight"

_MONTHS = (
    "January|February|March|April|May|June|July|"
    "August|September|October|November|December"
)
_WORD_COUNTS = {
    "zero": 0, "no": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11,
}
_KNOWN_SECTORS = (
    "Information Technology",
    "Communication Services",
    "Consumer Discretionary",
    "Consumer Staples",
    "Health Care",
    "Real Estate",
    "Financials",
    "Industrials",
    "Materials",
    "Utilities",
    "Energy",
)


def _signed(raw_num, direction=""):
    val = float(str(raw_num).replace(",", ""))
    if "decline" in direction.lower() or direction.lower() == "below":
        if val > 0:
            val = -val
    return round(val, 2)


def _round_num(raw_num, digits=2):
    return round(float(str(raw_num).replace(",", "")), digits)


def _parse_count(raw):
    text = raw.strip().lower()
    if text in _WORD_COUNTS:
        return _WORD_COUNTS[text]
    return int(text.replace(",", ""))


def _extract_stream_text(dec_bytes):
    s = dec_bytes.decode("latin1")
    out = []
    last_y = None
    token_re = re.compile(
        r"(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+Tm"
        r"|\((?:\\.|[^\\()])*\)\s*Tj"
        r"|\[(?:[^\[\]]|\((?:\\.|[^\\()])*\))*\]\s*TJ"
    )
    for blk in re.findall(r"BT\b(.*?)\bET", s, re.S):
        cur_y = last_y
        for m in token_re.finditer(blk):
            if m.group(2) is not None:
                cur_y = round(float(m.group(2)), 1)
                continue
            buf = [lit for lit in re.findall(r"\(((?:\\.|[^\\()])*)\)", m.group(0))]
            chunk = re.sub(r"\\([()\\])", r"\1", "".join(buf))
            if not chunk:
                continue
            if last_y is not None and cur_y is not None and abs(cur_y - last_y) > 2:
                out.append("\n")
            out.append(chunk)
            if cur_y is not None:
                last_y = cur_y
    return "".join(out)


def extract_pdf_commentary_pages(pdf_bytes, max_pages=18):
    """Extract text pages from the commentary section of a FactSet PDF."""
    streams = re.findall(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.S)
    all_texts = []
    insight_pages = []
    for st in streams:
        try:
            dec = zlib.decompress(st)
        except zlib.error:
            continue
        if b"BT" not in dec or (b"Tj" not in dec and b"TJ" not in dec):
            continue
        text = _extract_stream_text(dec)
        if not text.strip():
            continue
        all_texts.append(text)
        if "EARNINGS INSIGHT" in text:
            insight_pages.append(text)
            if len(insight_pages) >= max_pages:
                break
            # Stop right after hitting the chart scorecard section header
            if len(insight_pages) >= 10 and re.search(r"\bQ[1-4]\s+20\d\d:\s*Scorecard\b", text):
                break
    return insight_pages or all_texts


def _parse_report_date(page1_flat, final_url=""):
    m_date = re.search(rf"({_MONTHS})\s+\d{{1,2}},\s+20\d\d", page1_flat)
    if m_date:
        return datetime.strptime(m_date.group(0), "%B %d, %Y").strftime("%Y-%m-%d")
    m_file = re.search(r"EarningsInsight_(\d{2})(\d{2})(\d{2})[A-Z]?\.pdf", final_url)
    if m_file:
        return datetime.strptime(
            f"20{m_file.group(3)}-{m_file.group(1)}-{m_file.group(2)}", "%Y-%m-%d"
        ).strftime("%Y-%m-%d")
    raise ValueError("FactSet Earnings Insight date not found")


def _extract_sector_names(clause):
    found = []
    for sector in _KNOWN_SECTORS:
        m = re.search(re.escape(sector), clause, re.I)
        if m:
            found.append((m.start(), sector))
    found.sort()
    return [name for _, name in found]


def _extract_sector_values(clause, suffix=""):
    pattern = rf"({'|'.join(re.escape(s) for s in _KNOWN_SECTORS)})\s*\(([+-]?\d+(?:\.\d+)?){suffix}\)"
    items = []
    seen = set()
    for name, val in re.findall(pattern, clause, re.I):
        canonical = next((s for s in _KNOWN_SECTORS if s.lower() == name.lower()), name)
        if canonical in seen:
            continue
        seen.add(canonical)
        items.append({"name": canonical, "value": round(float(val), 2)})
    return items


def _parse_valuation(flat):
    m_full = re.search(
        r"Valuation:\s*The forward 12-month P/E ratio for the S&P 500 is\s*(\d+(?:\.\d+)?)"
        r"(?:\s*\([^)]*\))?\.?\s*This P/E ratio is\s+(?:above|below|equal to)\s+the 5-year average\s*\((\d+(?:\.\d+)?)\)"
        r"\s*(?:and|but)\s+(?:above|below|equal to)\s+the 10-year average\s*\((\d+(?:\.\d+)?)\)",
        flat,
        re.I,
    )
    m_val = m_full or re.search(
        r"Valuation:\s*The forward 12-month P/E ratio for the S&P 500 is\s*(\d+(?:\.\d+)?)",
        flat,
        re.I,
    )
    if not m_val:
        raise ValueError("FactSet S&P 500 forward P/E not found")
    fwd = _round_num(m_val.group(1))
    if not (1.0 <= fwd <= 500.0):
        raise ValueError(f"Forward P/E out of range: {fwd}")
    val = {"forwardPe": fwd}
    if m_full:
        val["forwardAvg5y"] = _round_num(m_full.group(2))
        val["forwardAvg10y"] = _round_num(m_full.group(3))
    m_prev = re.search(
        r"(?:below|above|equal to)\s+the forward 12-month P/E ratio of\s*(\d+(?:\.\d+)?)\s*recorded at the end of the\s+\w+\s+quarter",
        flat,
        re.I,
    )
    if m_prev:
        val["forwardPrevQuarterEnd"] = _round_num(m_prev.group(1))
    m_ttm = re.search(
        r"trailing 12-month P/E ratio is\s*(\d+(?:\.\d+)?),\s*which is\s+(?:above|below|equal to)\s+the 5-year average of\s*(\d+(?:\.\d+)?)"
        r"\s*(?:and|but)\s+(?:above|below|equal to)\s+the 10-year average of\s*(\d+(?:\.\d+)?)",
        flat,
        re.I,
    )
    if m_ttm:
        val["trailingPe"] = _round_num(m_ttm.group(1))
        val["trailingAvg5y"] = _round_num(m_ttm.group(2))
        val["trailingAvg10y"] = _round_num(m_ttm.group(3))
    m_pe_sec = re.search(
        r"At the sector level,\s*the\s+(.+?)\s+sectors?\s+have the highest forward 12-month P/E ratios,\s*while the\s+(.+?)\s+sectors?\s+have the lowest forward 12-month P/E ratios",
        flat,
        re.I,
    )
    if m_pe_sec:
        val["highestPeSectors"] = _extract_sector_values(m_pe_sec.group(1))
        val["lowestPeSectors"] = _extract_sector_values(m_pe_sec.group(2))
    return val


def _parse_metrics(page1_flat, flat):
    metrics = {}

    m_eg = re.search(
        r"Earnings Growth:\s*(-?\d+(?:\.\d+)?)%\s+The (estimated|blended|actual)[^.]*?"
        r"for (Q[1-4]\s+20\d\d) is (-?\d+(?:\.\d+)?)%,\s*which is (?:above|below|equal to) the 5-year average[^0-9-]*(-?\d+(?:\.\d+)?)%"
        r"\s*(?:and|but) (?:above|below|equal to) the 10-year average[^0-9-]*(-?\d+(?:\.\d+)?)%",
        flat,
        re.I,
    )
    if m_eg:
        metrics["earningsGrowth"] = {
            "quarter": m_eg.group(3),
            "basis": m_eg.group(2).lower(),
            "value": _round_num(m_eg.group(4)),
            "avg5y": _round_num(m_eg.group(5)),
            "avg10y": _round_num(m_eg.group(6)),
        }
    else:
        m_eg1 = re.search(
            r"Earnings Growth:\s*For (Q[1-4]\s+20\d\d),\s*the (estimated|blended|actual) \(year-over-year\) earnings (growth|decline) rate for the S&P 500 is (-?\d+(?:\.\d+)?)%",
            page1_flat,
            re.I,
        )
        if m_eg1:
            metrics["earningsGrowth"] = {
                "quarter": m_eg1.group(1),
                "basis": m_eg1.group(2).lower(),
                "value": _signed(m_eg1.group(4), m_eg1.group(3)),
            }

    if "earningsGrowth" in metrics:
        m_eg_start = re.search(
            r"expected to report \(year-\s*over-\s*year\) earnings (?:growth|decline) of (-?\d+(?:\.\d+)?)%,\s*"
            r"compared to the (?:estimated|blended|actual) \(year-\s*over-\s*year\) earnings (growth|decline) rate of (-?\d+(?:\.\d+)?)% on ([A-Za-z]+ \d{1,2})",
            flat,
            re.I,
        )
        if m_eg_start:
            metrics["earningsGrowth"]["startOfQuarter"] = _signed(m_eg_start.group(3), m_eg_start.group(2))
            metrics["earningsGrowth"]["startDate"] = m_eg_start.group(4)

    m_rg = re.search(
        r"Revenue Growth:\s*(-?\d+(?:\.\d+)?)%\s+The (estimated|blended|actual)[^.]*?"
        r"for (Q[1-4]\s+20\d\d) is (-?\d+(?:\.\d+)?)%,\s*which is (?:above|below|equal to) the 5-year average[^0-9-]*(-?\d+(?:\.\d+)?)%"
        r"\s*(?:and|but) (?:above|below|equal to) the 10-year average[^0-9-]*(-?\d+(?:\.\d+)?)%",
        flat,
        re.I,
    )
    if m_rg:
        metrics["revenueGrowth"] = {
            "quarter": m_rg.group(3),
            "basis": m_rg.group(2).lower(),
            "value": _round_num(m_rg.group(4)),
            "avg5y": _round_num(m_rg.group(5)),
            "avg10y": _round_num(m_rg.group(6)),
        }
        m_rg_start = re.search(
            r"expectations for revenue (growth|decline) of (-?\d+(?:\.\d+)?)% on ([A-Za-z]+ \d{1,2})",
            flat,
            re.I,
        )
        if m_rg_start:
            metrics["revenueGrowth"]["startOfQuarter"] = _signed(m_rg_start.group(2), m_rg_start.group(1))
            metrics["revenueGrowth"]["startDate"] = m_rg_start.group(3)

    m_mg = re.search(
        r"Net Profit Margin:\s*(-?\d+(?:\.\d+)?)%\s+The (?:estimated|blended|actual) net profit margin for the S&P 500 for (Q[1-4]\s+20\d\d) is (-?\d+(?:\.\d+)?)%.*?"
        r"year-ago net profit margin of (-?\d+(?:\.\d+)?)% and (?:above|below|equal to) the 5-year average of (-?\d+(?:\.\d+)?)%",
        flat,
        re.I,
    )
    if m_mg:
        metrics["netProfitMargin"] = {
            "quarter": m_mg.group(2),
            "value": _round_num(m_mg.group(3)),
            "yearAgo": _round_num(m_mg.group(4)),
            "avg5y": _round_num(m_mg.group(5)),
        }

    m_g = re.search(
        r"(\d+)\s+companies in the index have issued EPS guidance for (Q[1-4]\s+20\d\d)[^.]*?"
        r"(\d+)\s+have issued (positive|negative) EPS guidance and (\d+)\s+have issued (positive|negative) EPS guidance",
        flat,
        re.I,
    )
    if m_g:
        counts = {m_g.group(4).lower(): int(m_g.group(3)), m_g.group(6).lower(): int(m_g.group(5))}
        guidance = {
            "quarter": m_g.group(2),
            "total": int(m_g.group(1)),
            "positive": counts.get("positive", 0),
            "negative": counts.get("negative", 0),
        }
        m_g_cnt = re.search(
            r"number of companies issuing positive EPS guidance is (?:above|below|equal to) the 5-year average of (\d+)"
            r"\s*(?:and|but) (?:above|below|equal to) the 10-year average of (\d+)",
            flat,
            re.I,
        )
        if m_g_cnt:
            guidance["avg5yPositive"] = int(m_g_cnt.group(1))
            guidance["avg10yPositive"] = int(m_g_cnt.group(2))
        m_g_pct = re.search(
            r"percentage of S&P 500 companies issuing positive EPS guidance for Q[1-4]\s+20\d\d is (\d+(?:\.\d+)?)%.*?"
            r"5-year average of (\d+(?:\.\d+)?)% and (?:above|below|equal to) the 10-year average of (\d+(?:\.\d+)?)%",
            flat,
            re.I,
        )
        if m_g_pct:
            guidance["positivePct"] = _round_num(m_g_pct.group(1), 1)
            guidance["avg5yPositivePct"] = _round_num(m_g_pct.group(2), 1)
            guidance["avg10yPositivePct"] = _round_num(m_g_pct.group(3), 1)
        metrics["guidance"] = guidance
    else:
        m_g1 = re.search(
            r"Earnings Guidance:\s*For (Q[1-4]\s+20\d\d),\s*(\d+)\s+S&P 500 companies have issued (negative|positive) EPS guidance"
            r"\s+and (\d+)\s+S&P 500 companies have issued (negative|positive) EPS guidance",
            page1_flat,
            re.I,
        )
        if m_g1:
            counts = {m_g1.group(3).lower(): int(m_g1.group(2)), m_g1.group(5).lower(): int(m_g1.group(4))}
            pos = counts.get("positive", 0)
            neg = counts.get("negative", 0)
            metrics["guidance"] = {
                "quarter": m_g1.group(1),
                "positive": pos,
                "negative": neg,
                "total": pos + neg,
            }

    m_sc = re.search(
        r"Earnings Scorecard:\s*For (Q[1-4]\s+20\d\d)[^.]*?(\d+)% of S&P 500 companies (?:have reported|reporting) actual results[^.]*?"
        r"(\d+)% of S&P 500 companies have reported a positive EPS surprise and (\d+)% of S&P 500 companies have reported a positive revenue surprise",
        page1_flat,
        re.I,
    )
    if m_sc:
        scorecard = {
            "quarter": m_sc.group(1),
            "reportedPct": int(m_sc.group(2)),
            "epsBeatPct": int(m_sc.group(3)),
            "revBeatPct": int(m_sc.group(4)),
        }
        m_sup = re.search(
            r"Earnings Surprise:[^.]*?reporting earnings (?:that are )?(\d+(?:\.\d+)?)% (above|below) estimates",
            page1_flat,
            re.I,
        )
        if m_sup:
            scorecard["epsSurprisePct"] = _signed(m_sup.group(1), m_sup.group(2))
        metrics["scorecard"] = scorecard

    return metrics


def _parse_targets(flat):
    m = re.search(
        r"bottom-up target price for the S&P 500 is ([\d,]+(?:\.\d+)?),\s*which is (\d+(?:\.\d+)?)% (above|below) the closing price of ([\d,]+(?:\.\d+)?)",
        flat,
        re.I,
    )
    if not m:
        return None
    targets = {
        "targetPrice": _round_num(m.group(1)),
        "upsidePct": _signed(m.group(2), m.group(3)),
        "closingPrice": _round_num(m.group(4)),
    }
    m_sec = re.search(
        r"At the sector level,\s*the\s+(.+?)\s+sectors?\s+(?:are|is)\s+expected to see the largest price increases.*?"
        r"On the other hand,\s*the\s+(.+?)\s+sectors?\s+(?:are|is)\s+expected to see the smallest price increases",
        flat,
        re.I,
    )
    if m_sec:
        targets["topUpsideSectors"] = _extract_sector_values(m_sec.group(1), "%")
        targets["bottomUpsideSectors"] = _extract_sector_values(m_sec.group(2), "%")
    return targets


def _parse_ratings(flat):
    m = re.search(
        r"there are ([\d,]+) ratings on stocks in the S&P 500\.\s*Of these(?: [\d,]+)? ratings,\s*"
        r"(\d+(?:\.\d+)?)% are Buy ratings,\s*(\d+(?:\.\d+)?)% are Hold ratings,\s*and (\d+(?:\.\d+)?)% are Sell ratings",
        flat,
        re.I,
    )
    if not m:
        return None
    ratings = {
        "total": int(m.group(1).replace(",", "")),
        "buyPct": _round_num(m.group(2), 1),
        "holdPct": _round_num(m.group(3), 1),
        "sellPct": _round_num(m.group(4), 1),
    }
    m_avg = re.search(
        r"percentage of Buy ratings is (?:above|below|equal to) its 5-year \(month-end\) average of (\d+(?:\.\d+)?)%",
        flat,
        re.I,
    )
    if m_avg:
        ratings["buyAvg5y"] = _round_num(m_avg.group(1), 1)
    m_sec = re.search(
        r"At the sector level,\s*(?:the\s+)?([^.]+?)\s+sectors?\s+have the highest percentages of Buy ratings,\s*"
        r"while the\s+([^.]+?)\s+sectors?\s+(?:has|have) the lowest percentage of Buy ratings",
        flat,
        re.I,
    )
    if m_sec:
        ratings["topBuySectors"] = _extract_sector_values(m_sec.group(1), "%")
        ratings["bottomBuySectors"] = _extract_sector_values(m_sec.group(2), "%")
    else:
        m_top = re.search(
            r"analysts are most optimistic on the\s+([^.]+?)\s+sectors?,.*?highest percentages of Buy ratings",
            flat,
            re.I,
        )
        m_bot = re.search(
            r"most pessimistic on the\s+([^.]+?)\s+sectors?,.*?lowest percentage of Buy ratings",
            flat,
            re.I,
        )
        if m_top:
            ratings["topBuySectors"] = _extract_sector_values(m_top.group(1), "%")
        if m_bot:
            ratings["bottomBuySectors"] = _extract_sector_values(m_bot.group(1), "%")
    return ratings


def _parse_forward_estimates(flat):
    rows = []
    seen = set()
    pattern = (
        r"For ((?:Q[1-4]|CY)\s+20\d\d),\s+(?:S&P 500 companies are expected to report|analysts are projecting)\s+"
        r"(?:year-over-year\s+)?(growth in earnings|earnings growth|earnings decline|decline in earnings)\s+of\s+(-?\d+(?:\.\d+)?)%"
        r"\s+and\s+(?:year-over-year\s+)?(growth in revenues|revenue growth|revenue decline|decline in revenues)\s+of\s+(-?\d+(?:\.\d+)?)%"
    )
    for period, e_dir, e_val, r_dir, r_val in re.findall(pattern, flat, re.I):
        if period in seen:
            continue
        seen.add(period)
        rows.append({
            "period": period,
            "earnings": _signed(e_val, e_dir),
            "revenue": _signed(r_val, r_dir),
        })
    return rows


def _parse_sectors(page1_flat, flat):
    sectors = {}
    m_eg_lead = re.search(
        r"Earnings Growth:[^.]*?\..*?double-digit growth,\s*led by the ([^.]+?) sectors?\.",
        flat,
        re.I,
    )
    if m_eg_lead:
        sectors["earningsGrowthLeaders"] = _extract_sector_names(m_eg_lead.group(1))
    m_eg_dec = re.search(
        r"On the other hand,\s*the ([^.]+?) sectors? (?:is|are) (?:the only sectors?\s+)?(?:projected|predicted) to report a year-over-year decline in earnings",
        flat,
        re.I,
    )
    if m_eg_dec:
        sectors["earningsDeclineSectors"] = _extract_sector_names(m_eg_dec.group(1))
    m_rg_lead = re.search(
        r"Revenue Growth:[^.]*?\..*?double-digit growth,\s*led by the ([^.]+?) sectors?\.",
        flat,
        re.I,
    )
    if m_rg_lead:
        sectors["revenueGrowthLeaders"] = _extract_sector_names(m_rg_lead.group(1))
    m_rev_up = re.search(
        r"Earnings Revisions:.*?\b(zero|no|one|two|three|four|five|six|seven|eight|nine|ten|eleven|\d+)\s+sectors?\s+are\s+expected\s+to\s+report\s+higher\s+earnings",
        page1_flat,
        re.I,
    )
    if m_rev_up:
        sectors["epsRevisionUpCount"] = _parse_count(m_rev_up.group(1))
    return sectors


def _parse_topics(all_text):
    topics = []
    seen = set()
    for idx_str, title in re.findall(r"Topic of the Week:\s*(\d+)\s*\n([^\n]+)", all_text):
        clean_title = re.sub(r"\s+", " ", title).strip()
        idx = int(idx_str)
        if not clean_title or idx in seen:
            continue
        seen.add(idx)
        topics.append({"index": idx, "title": clean_title})
    return topics


def factset_weekly_brief(pdf_bytes, final_url=""):
    """Parse a FactSet Earnings Insight PDF into structured JSON fields."""
    pages = extract_pdf_commentary_pages(pdf_bytes)
    if not pages:
        raise ValueError("No readable text streams in FactSet PDF")

    page1_flat = re.sub(r"\s+", " ", pages[0]).strip()
    all_text = "\n".join(pages)
    flat = re.sub(r"\s+", " ", all_text).strip()

    report_date = _parse_report_date(page1_flat, final_url)
    valuation = _parse_valuation(flat)
    metrics = _parse_metrics(page1_flat, flat)
    targets = _parse_targets(flat)
    ratings = _parse_ratings(flat)
    forward_estimates = _parse_forward_estimates(flat)
    sectors = _parse_sectors(page1_flat, flat)
    topics = _parse_topics(all_text)

    m_notice = re.search(
        r"(The FactSet Earnings Insight report will not be published[^.]+\.(?:\s*The next edition[^.]+\.)?)",
        page1_flat,
    )
    m_next = re.search(r"Companies Reporting Next Week:\s*(\d+)", flat, re.I)

    quarter = (
        (metrics.get("scorecard") or {}).get("quarter")
        or (metrics.get("earningsGrowth") or {}).get("quarter")
        or (metrics.get("guidance") or {}).get("quarter")
    )

    brief = {
        "reportDate": report_date,
        "source": "FactSet Earnings Insight",
        "url": FACTSET_EARNINGS_INSIGHT,
        "valuation": valuation,
    }
    if final_url and final_url.startswith("https://"):
        brief["pdfUrl"] = final_url
    if m_notice:
        brief["notice"] = m_notice.group(1).strip()
    if quarter:
        brief["quarter"] = quarter
    if metrics:
        brief["metrics"] = metrics
    if targets:
        brief["targets"] = targets
    if ratings:
        brief["ratings"] = ratings
    if forward_estimates:
        brief["forwardEstimates"] = forward_estimates
    if sectors:
        brief["sectors"] = sectors
    if m_next:
        brief["reportingNextWeek"] = int(m_next.group(1))
    if topics:
        brief["topics"] = topics
    return brief
