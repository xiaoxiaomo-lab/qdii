"""Parse the weekly FactSet Earnings Insight PDF into a structured JSON archive."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zlib

FACTSET_EARNINGS_INSIGHT = "https://advantage.factset.com/earningsinsight"
FACTSET_ARCHIVE_BASE = (
    "https://advantage.factset.com/hubfs/Website/Resources%20Section/"
    "Research%20Desk/Earnings%20Insight/"
)
MAX_REPORTS = 260
CN = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parents[1]
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "Chrome/126.0.0.0 Safari/537.36"
)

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


def _decode_cmap_hex(hex_str):
    if len(hex_str) >= 4 and len(hex_str) % 2 == 0:
        try:
            return bytes.fromhex(hex_str).decode("utf-16-be")
        except UnicodeDecodeError:
            pass
    try:
        return chr(int(hex_str, 16))
    except ValueError:
        return ""


def _parse_cmap(text):
    cmap = {}
    for blk in re.findall(r"\bbeginbfchar\b(.*?)\bendbfchar\b", text, re.S):
        for src, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", blk):
            decoded = _decode_cmap_hex(dst)
            if decoded:
                cmap[int(src, 16)] = decoded
    for blk in re.findall(r"\bbeginbfrange\b(.*?)\bendbfrange\b", text, re.S):
        for m in re.finditer(
            r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(?:<([0-9A-Fa-f]+)>|\[([^\]]+)\])",
            blk,
        ):
            lo = int(m.group(1), 16)
            hi = int(m.group(2), 16)
            if m.group(3) is not None:
                start_dst = int(m.group(3), 16)
                for offset in range(max(0, hi - lo + 1)):
                    try:
                        cmap[lo + offset] = chr(start_dst + offset)
                    except ValueError:
                        continue
            elif m.group(4) is not None:
                dsts = re.findall(r"<([0-9A-Fa-f]+)>", m.group(4))
                for offset, dst in enumerate(dsts):
                    if lo + offset > hi:
                        break
                    decoded = _decode_cmap_hex(dst)
                    if decoded:
                        cmap[lo + offset] = decoded
    return cmap


def _decode_pdf_stream(body):
    m_st = re.search(rb"stream\r?\n(.*?)\r?\n?endstream", body, re.S)
    if not m_st:
        return None
    raw = m_st.group(1)
    header = body[:m_st.start()]
    if b"/FlateDecode" in header:
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return None
    try:
        return zlib.decompress(raw)
    except zlib.error:
        return raw


def _parse_pdf_font_maps(pdf_bytes):
    objs = {
        int(m.group(1)): m.group(2)
        for m in re.finditer(rb"(\d+)\s+0\s+obj\b(.*?)endobj", pdf_bytes, re.S)
    }
    obj_cmaps = {}
    font_to_unicode = {}
    font_refs = {}
    tu_re = re.compile(rb"/ToUnicode\s+(\d+)\s+0\s+R")
    fref_re = re.compile(rb"/F(\d+)\s+(\d+)\s+0\s+R")

    for obj_id, body in objs.items():
        dec = _decode_pdf_stream(body)
        if dec and b"begincmap" in dec:
            parsed = _parse_cmap(dec.decode("latin1"))
            if parsed:
                obj_cmaps[obj_id] = parsed
        m_tu = tu_re.search(body)
        if m_tu:
            font_to_unicode[obj_id] = int(m_tu.group(1))
        for fnum, ref_id in fref_re.findall(body):
            font_refs.setdefault(f"/F{fnum.decode('ascii')}", []).append(int(ref_id))

    font_obj_cmaps = {
        fid: obj_cmaps[tu_id]
        for fid, tu_id in font_to_unicode.items()
        if tu_id in obj_cmaps
    }
    global_cmaps = {}
    for fname, ref_ids in font_refs.items():
        for ref_id in ref_ids:
            if ref_id in font_obj_cmaps:
                global_cmaps[fname] = font_obj_cmaps[ref_id]
                break
    return objs, font_obj_cmaps, global_cmaps


def _extract_font_cmaps(pdf_bytes):
    _, _, global_cmaps = _parse_pdf_font_maps(pdf_bytes)
    return global_cmaps


def _decode_pdf_hex_string(hex_str, cmap):
    if not cmap:
        return ""
    clean = re.sub(r"\s+", "", hex_str)
    if len(clean) < 4 or len(clean) % 4 != 0:
        return ""
    chars = []
    for i in range(0, len(clean), 4):
        code = int(clean[i:i + 4], 16)
        chars.append(cmap.get(code, ""))
    return "".join(chars)


def _extract_stream_text(dec_bytes, font_cmaps=None):
    s = dec_bytes.decode("latin1")
    out = []
    last_y = None
    cur_font = None
    token_re = re.compile(
        r"(/F\d+)\s+-?\d+(?:\.\d+)?\s+Tf"
        r"|(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+Tm"
        r"|\((?:\\.|[^\\()])*\)\s*Tj"
        r"|<[0-9A-Fa-f\s]*>\s*Tj"
        r"|\[(?:[^\[\]]|\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>)*\]\s*TJ"
    )
    part_re = re.compile(r"\(((?:\\.|[^\\()])*)\)|<([0-9A-Fa-f\s]+)>")
    for blk in re.findall(r"BT\b(.*?)\bET", s, re.S):
        cur_y = last_y
        for m in token_re.finditer(blk):
            if m.group(1) is not None:
                cur_font = m.group(1)
                continue
            if m.group(3) is not None:
                cur_y = round(float(m.group(3)), 1)
                continue
            cmap = font_cmaps.get(cur_font) if font_cmaps and cur_font else None
            buf = []
            for pm in part_re.finditer(m.group(0)):
                if pm.group(1) is not None:
                    buf.append(re.sub(r"\\([()\\])", r"\1", pm.group(1)))
                elif pm.group(2) is not None and cmap:
                    buf.append(_decode_pdf_hex_string(pm.group(2), cmap))
            chunk = "".join(buf)
            if not chunk:
                continue
            if last_y is not None and cur_y is not None and abs(cur_y - last_y) > 2:
                out.append("\n")
            out.append(chunk)
            if cur_y is not None:
                last_y = cur_y
    return "".join(out)


def extract_pdf_commentary_pages(pdf_bytes, max_pages=26):
    """Extract text pages from the commentary section of a FactSet PDF."""
    objs, font_obj_cmaps, global_cmaps = _parse_pdf_font_maps(pdf_bytes)
    all_texts = []
    insight_pages = []

    def _record_text(text):
        all_texts.append(text)
        if "EARNINGS INSIGHT" in text:
            insight_pages.append(text)
            if len(insight_pages) >= max_pages:
                return True
            # Stop right after hitting the chart scorecard section header
            if len(insight_pages) >= 10 and re.search(r"\bQ[1-4]\s+20\d\d:\s*Scorecard\b", text):
                return True
        return False

    page_by_id = {}
    for oid, body in objs.items():
        if not re.search(rb"/Type\s*/Page\b", body) or re.search(rb"/Type\s*/Pages\b", body):
            continue
        m_arr = re.search(rb"/Contents\s*\[([^\]]+)\]", body, re.S)
        if m_arr:
            cids = [int(x) for x in re.findall(rb"(\d+)\s+0\s+R", m_arr.group(1))]
        else:
            m_one = re.search(rb"/Contents\s+(\d+)\s+0\s+R", body)
            cids = [int(m_one.group(1))] if m_one else []
        if not cids:
            continue
        m_res = re.search(rb"/Resources\s+(\d+)\s+0\s+R", body)
        res_body = objs.get(int(m_res.group(1)), b"") if m_res else body
        fmap = {}
        for fnum, ref in re.findall(rb"/F(\d+)\s+(\d+)\s+0\s+R", res_body):
            rid = int(ref)
            if rid in font_obj_cmaps:
                fmap[f"/F{fnum.decode('ascii')}"] = font_obj_cmaps[rid]
        page_by_id[oid] = (cids, fmap)

    ordered_pages = []
    if page_by_id:
        root_pages = None
        for body in objs.values():
            if re.search(rb"/Type\s*/Catalog\b", body):
                m_p = re.search(rb"/Pages\s+(\d+)\s+0\s+R", body)
                if m_p:
                    root_pages = int(m_p.group(1))
                    break

        visited = set()

        def _walk_pages(node_id):
            if node_id in visited:
                return
            visited.add(node_id)
            if node_id in page_by_id:
                ordered_pages.append(page_by_id[node_id])
                return
            body = objs.get(node_id, b"")
            m_kids = re.search(rb"/Kids\s*\[([^\]]+)\]", body, re.S)
            if m_kids:
                for kid in re.findall(rb"(\d+)\s+0\s+R", m_kids.group(1)):
                    _walk_pages(int(kid))

        if root_pages is not None:
            _walk_pages(root_pages)
        if not ordered_pages:
            ordered_pages = [page_by_id[k] for k in sorted(page_by_id)]

    if ordered_pages:
        for cids, fmap in ordered_pages:
            parts = []
            page_cmaps = fmap or global_cmaps
            for cid in cids:
                dec = _decode_pdf_stream(objs.get(cid, b""))
                if not dec or b"BT" not in dec or (b"Tj" not in dec and b"TJ" not in dec):
                    continue
                t = _extract_stream_text(dec, page_cmaps)
                if t.strip():
                    parts.append(t)
            text = "\n".join(parts)
            if not text.strip():
                continue
            if _record_text(text):
                break
        if insight_pages or all_texts:
            return insight_pages or all_texts

    streams = re.findall(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.S)
    for st in streams:
        try:
            dec = zlib.decompress(st)
        except zlib.error:
            continue
        if b"BT" not in dec or (b"Tj" not in dec and b"TJ" not in dec):
            continue
        text = _extract_stream_text(dec, global_cmaps)
        if not text.strip():
            continue
        if _record_text(text):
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


def _parse_valuation(flat, *, required=True):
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
        if not required:
            return {}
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
        r"Earnings (Growth|Decline):\s*(-?\d+(?:\.\d+)?)%\s+The (estimated|blended|actual)[^.]*?"
        r"for (Q[1-4]\s+20\d\d) is (-?\d+(?:\.\d+)?)%,\s*which is (?:above|below|equal to) the 5-year average[^0-9-]*(-?\d+(?:\.\d+)?)%"
        r"\s*(?:and|but) (?:above|below|equal to) the 10-year average[^0-9-]*(-?\d+(?:\.\d+)?)%",
        flat,
        re.I,
    )
    if m_eg:
        metrics["earningsGrowth"] = {
            "quarter": m_eg.group(4),
            "basis": m_eg.group(3).lower(),
            "value": _signed(m_eg.group(5), m_eg.group(1)),
            "avg5y": _round_num(m_eg.group(6)),
            "avg10y": _round_num(m_eg.group(7)),
        }
    else:
        m_eg1 = re.search(
            r"Earnings (?:Growth|Decline):\s*For (Q[1-4]\s+20\d\d),\s*the (estimated|blended|actual) \(year-over-year\) earnings (growth|decline)(?: rate)? for the S&P 500 is (-?\d+(?:\.\d+)?)%",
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
            r"compared to the (?:estimated|blended|actual) \(year-\s*over-\s*year\) earnings (growth|decline)(?: rate)? of (-?\d+(?:\.\d+)?)% on ([A-Za-z]+ \d{1,2})",
            flat,
            re.I,
        )
        if m_eg_start:
            metrics["earningsGrowth"]["startOfQuarter"] = _signed(m_eg_start.group(3), m_eg_start.group(2))
            metrics["earningsGrowth"]["startDate"] = m_eg_start.group(4)

    m_rg = re.search(
        r"Revenue (Growth|Decline):\s*(-?\d+(?:\.\d+)?)%\s+The (estimated|blended|actual)[^.]*?"
        r"for (Q[1-4]\s+20\d\d) is (-?\d+(?:\.\d+)?)%,\s*which is (?:above|below|equal to) the 5-year average[^0-9-]*(-?\d+(?:\.\d+)?)%"
        r"\s*(?:and|but) (?:above|below|equal to) the 10-year average[^0-9-]*(-?\d+(?:\.\d+)?)%",
        flat,
        re.I,
    )
    if m_rg:
        metrics["revenueGrowth"] = {
            "quarter": m_rg.group(4),
            "basis": m_rg.group(3).lower(),
            "value": _signed(m_rg.group(5), m_rg.group(1)),
            "avg5y": _round_num(m_rg.group(6)),
            "avg10y": _round_num(m_rg.group(7)),
        }
        m_rg_start = re.search(
            r"expectations for revenue (growth|decline) of (-?\d+(?:\.\d+)?)% on ([A-Za-z]+ \d{1,2})",
            flat,
            re.I,
        )
        if m_rg_start:
            metrics["revenueGrowth"]["startOfQuarter"] = _signed(m_rg_start.group(2), m_rg_start.group(1))
            metrics["revenueGrowth"]["startDate"] = m_rg_start.group(3)
    else:
        m_rg1 = re.search(
            r"Revenue (?:Growth|Decline):\s*For (Q[1-4]\s+20\d\d),\s*the (estimated|blended|actual) \(year-over-year\) revenue (growth|decline)(?: rate)? for the S&P 500 is (-?\d+(?:\.\d+)?)%",
            page1_flat,
            re.I,
        )
        if m_rg1:
            metrics["revenueGrowth"] = {
                "quarter": m_rg1.group(1),
                "basis": m_rg1.group(2).lower(),
                "value": _signed(m_rg1.group(4), m_rg1.group(3)),
            }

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
        r"(\d+)% of S&P 500 companies (?:have|has) reported a positive EPS surprise and (\d+)% of S&P 500 companies (?:have|has) reported a positive revenue surprise",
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
            r"Earnings Surprise:[^.]*?reporting earnings (?:that are )?(\d+(?:\.\d+)?)% (above|below) (?:estimates|expectations)",
            page1_flat,
            re.I,
        ) or re.search(
            r"In aggregate,\s*companies are reporting earnings that are (\d+(?:\.\d+)?)% (above|below) (?:estimates|expectations)",
            flat,
            re.I,
        )
        if m_sup:
            scorecard["epsSurprisePct"] = _signed(m_sup.group(1), m_sup.group(2))
        metrics["scorecard"] = scorecard

    return metrics


def _parse_targets(flat):
    m = re.search(
        r"bottom-up target price for the S&P 500 is ([\d,]+(?:\.\d+)?)(?:\s*\([^)]*\))?,\s*which is (\d+(?:\.\d+)?)% (above|below) the (?:\([^)]*\)\s+)?closing price of ([\d,]+(?:\.\d+)?)",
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
    window = flat[m.end():m.end() + 700]
    m_sec = re.search(
        r"At the sector level,\s*the\s+(.+?)\s+sectors?\s+(?:are|is)\s+expected to see the largest price increases?.*?"
        r"On the other hand,\s*the\s+(.+?)\s+sectors?\s+(?:are|is)\s+expected to see the smallest price increases?",
        window,
        re.I,
    )
    if m_sec:
        targets["topUpsideSectors"] = _extract_sector_values(m_sec.group(1), "%")
        targets["bottomUpsideSectors"] = _extract_sector_values(m_sec.group(2), "%")
    return targets


def _parse_ratings(flat):
    m = re.search(
        r"there are ([\d,]+) ratings on stocks in the S&P 500(?:\s*\([^)]*\))?\.\s*Of these(?: [\d,]+)? ratings,\s*"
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
    m_eg_hdr = re.search(r"Earnings (?:Growth|Decline):\s*-?\d+(?:\.\d+)?%", flat, re.I)
    if m_eg_hdr:
        window = flat[m_eg_hdr.end():m_eg_hdr.end() + 900]
        m_eg_lead = re.search(
            r"double-digit growth,\s*led by the ([^.]+?) sectors?\.",
            window,
            re.I,
        )
        if m_eg_lead:
            sectors["earningsGrowthLeaders"] = _extract_sector_names(m_eg_lead.group(1))
    m_eg_dec = re.search(
        r"On the other hand,\s*the ([^.]+?) sectors? (?:is|are) (?:the only sectors?\s+)?(?:(?:projected|predicted) to report|reporting(?:\s*\(or have reported\))?) a year-over-year decline in earnings",
        flat,
        re.I,
    )
    if m_eg_dec:
        sectors["earningsDeclineSectors"] = _extract_sector_names(m_eg_dec.group(1))
    m_rg_hdr = re.search(r"Revenue (?:Growth|Decline):\s*-?\d+(?:\.\d+)?%", flat, re.I)
    if m_rg_hdr:
        window = flat[m_rg_hdr.end():m_rg_hdr.end() + 900]
        m_rg_lead = re.search(
            r"double-digit growth,\s*led by the ([^.]+?) sectors?\.",
            window,
            re.I,
        )
        if m_rg_lead:
            sectors["revenueGrowthLeaders"] = _extract_sector_names(m_rg_lead.group(1))
    m_rev_up = re.search(
        r"Earnings Revisions:.*?\b(zero|no|one|two|three|four|five|six|seven|eight|nine|ten|eleven|\d+)\s+sectors?\s+(?:are\s+)?(?:expected\s+to\s+report|reporting(?:\s*\(or\s+have\s+reported\))?)\s+higher\s+earnings",
        page1_flat,
        re.I,
    )
    if m_rev_up:
        sectors["epsRevisionUpCount"] = _parse_count(m_rev_up.group(1))
    return sectors


def _clean_topic_title(raw_title):
    cleaned = re.sub(r"\s+", " ", raw_title).strip()
    cleaned = cleaned.replace("\u201c", '"').replace("\u201d", '"')
    cleaned = cleaned.replace("\u2018", "'").replace("\u2019", "'")
    return cleaned


def _parse_topics(pages):
    topics = []
    seen = set()
    for page in pages:
        if "Table of Contents" in page:
            continue
        page_norm = re.sub(r"(\d)[ \t]*\n[ \t]*(st|nd|rd|th)[ \t]*\n[ \t]*", r"\1\2 ", page, flags=re.I)
        for idx_str, title in re.findall(r"Topic of the Week:\s*(\d+)\s*\n([^\n]+)", page_norm):
            clean_title = _clean_topic_title(title)
            idx = int(idx_str)
            if not clean_title or re.fullmatch(r"\d+", clean_title) or idx in seen:
                continue
            seen.add(idx)
            topics.append({"index": idx, "title": clean_title})
        for title in re.findall(r"Topic of the Week[ \t]*\n([^\n]+)", page_norm):
            clean_title = _clean_topic_title(title)
            if not clean_title or re.fullmatch(r"\d+", clean_title) or 1 in seen:
                continue
            seen.add(1)
            topics.append({"index": 1, "title": clean_title})
    return topics


def _is_stale_quarter(quarter_str, report_date):
    m_q = re.fullmatch(r"Q([1-4])\s+(20\d\d)", str(quarter_str or "").strip(), re.I)
    if not m_q or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(report_date or "")):
        return False
    qnum, qyr = int(m_q.group(1)), int(m_q.group(2))
    yr, mo = int(report_date[:4]), int(report_date[5:7])
    return (
        qyr < yr - 1
        or (mo >= 4 and qyr < yr)
        or (mo <= 3 and qyr == yr - 1 and qnum != 4)
    )


def _normalize_metric_quarters(metrics, report_date, page1_flat):
    """Fix occasional FactSet inner-page copy-paste quarter typos (e.g. Q4 2024 on Jan 2026)."""
    if not metrics or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(report_date or "")):
        return
    yr, mo = int(report_date[:4]), int(report_date[5:7])
    m_p1 = re.search(
        r"Earnings (?:Growth|Decline):\s*For (Q[1-4]\s+20\d\d)\b",
        page1_flat,
        re.I,
    )
    p1_eg_q = m_p1.group(1) if m_p1 else None
    raw_candidates = [
        p1_eg_q,
        (metrics.get("scorecard") or {}).get("quarter"),
        (metrics.get("earningsGrowth") or {}).get("quarter"),
        (metrics.get("revenueGrowth") or {}).get("quarter"),
        (metrics.get("netProfitMargin") or {}).get("quarter"),
    ]
    valid_candidates = [
        q for q in raw_candidates if q and not _is_stale_quarter(q, report_date)
    ]
    for key in ("earningsGrowth", "revenueGrowth", "netProfitMargin"):
        entry = metrics.get(key)
        if not isinstance(entry, dict) or not entry.get("quarter"):
            continue
        cur_q = entry["quarter"]
        if not _is_stale_quarter(cur_q, report_date):
            continue
        m_q = re.fullmatch(r"Q([1-4])\s+(20\d\d)", str(cur_q).strip(), re.I)
        if not m_q:
            continue
        qnum = int(m_q.group(1))
        if key == "earningsGrowth" and p1_eg_q and not _is_stale_quarter(p1_eg_q, report_date):
            entry["quarter"] = p1_eg_q
            continue
        same_q = next(
            (q for q in valid_candidates if q.upper().startswith(f"Q{qnum} ")),
            None,
        )
        if same_q:
            entry["quarter"] = same_q
        else:
            fixed_yr = yr - 1 if (mo <= 3 and qnum == 4) else yr
            entry["quarter"] = f"Q{qnum} {fixed_yr}"


def factset_weekly_brief(pdf_bytes, final_url=""):
    """Parse a FactSet Earnings Insight PDF into structured JSON fields."""
    pages = extract_pdf_commentary_pages(pdf_bytes)
    if not pages:
        raise ValueError("No readable text streams in FactSet PDF")

    page1_flat = re.sub(r"\s+", " ", pages[0]).strip()
    all_text = "\n".join(pages)
    flat = re.sub(r"\s+", " ", all_text).strip()

    report_date = _parse_report_date(page1_flat, final_url)
    metrics = _parse_metrics(page1_flat, flat)
    _normalize_metric_quarters(metrics, report_date, page1_flat)
    valuation = _parse_valuation(flat, required=False)
    if valuation.get("forwardPe") is None and not (
        metrics.get("earningsGrowth")
        or metrics.get("revenueGrowth")
        or metrics.get("scorecard")
    ):
        raise ValueError("FactSet S&P 500 forward P/E not found")
    targets = _parse_targets(flat)
    ratings = _parse_ratings(flat)
    forward_estimates = _parse_forward_estimates(flat)
    sectors = _parse_sectors(page1_flat, flat)
    topics = _parse_topics(pages)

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


def forward_pe_from_brief(brief):
    """Extract the validated S&P 500 Forward P/E payload for valuation.json."""
    if not isinstance(brief, dict):
        raise ValueError("Invalid FactSet brief")
    report_date = str(brief.get("reportDate") or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", report_date):
        raise ValueError(f"Invalid FactSet reportDate: {report_date!r}")
    val = brief.get("valuation")
    if not isinstance(val, dict) or val.get("forwardPe") is None:
        raise ValueError("Missing FactSet valuation.forwardPe")
    fwd = float(val["forwardPe"])
    if not (1.0 <= fwd <= 500.0):
        raise ValueError(f"Forward P/E out of range: {fwd}")
    result = {
        "value": round(fwd, 2),
        "asOf": report_date,
        "source": "FactSet",
        "basis": "S&P 500",
        "url": brief.get("url") or FACTSET_EARNINGS_INSIGHT,
    }
    for src_key, dst_key in (("forwardAvg5y", "avg5y"), ("forwardAvg10y", "avg10y")):
        if val.get(src_key) is not None:
            result[dst_key] = round(float(val[src_key]), 2)
    return result


def download_pdf(url):
    """Download a PDF without retrying HTTP 404 responses."""
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/pdf,*/*"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=20) as response:
                data = response.read(10_000_000)
                if not data.startswith(b"%PDF"):
                    raise ValueError(f"Response is not a PDF: {url}")
                return response.geturl(), data
        except HTTPError as exc:
            if exc.code == 404:
                raise
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def load_archive(path):
    """Load existing reports from data/factset.json (supports legacy single-object schema)."""
    p = Path(path)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    if isinstance(data.get("reports"), list):
        return [r for r in data["reports"] if isinstance(r, dict) and r.get("reportDate") and isinstance(r.get("valuation"), dict)]
    if data.get("reportDate") and isinstance(data.get("valuation"), dict):
        legacy = {k: v for k, v in data.items() if k != "asOf"}
        return [legacy]
    return []


def merge_reports(existing, incoming, *, max_reports=MAX_REPORTS):
    """Merge weekly briefs by reportDate (incoming wins), newest first, capped to max_reports."""
    by_date = {}
    for item in existing:
        if isinstance(item, dict) and item.get("reportDate") and isinstance(item.get("valuation"), dict):
            by_date[item["reportDate"]] = item
    for item in incoming:
        if isinstance(item, dict) and item.get("reportDate") and isinstance(item.get("valuation"), dict):
            by_date[item["reportDate"]] = item
    ordered = [by_date[k] for k in sorted(by_date.keys(), reverse=True)]
    return ordered[:max_reports]


def _latest_friday(today_date=None):
    cur = today_date or datetime.now(CN).date()
    days_since_friday = (cur.weekday() - 4) % 7
    return cur - timedelta(days=days_since_friday)


def _fetch_edition_for_friday(friday_date):
    """Fetch a FactSet edition for Friday, falling back to Thursday on holiday weeks."""
    for candidate in (friday_date, friday_date - timedelta(days=1)):
        tag = candidate.strftime("%m%d%y")
        for suffix in ("A.pdf", ".pdf"):
            url = f"{FACTSET_ARCHIVE_BASE}EarningsInsight_{tag}{suffix}"
            try:
                return download_pdf(url)
            except HTTPError as exc:
                if exc.code == 404:
                    continue
                print(f"::warning::FactSet probe {url}: {exc}", file=sys.stderr)
                return None
            except (OSError, ValueError) as exc:
                print(f"::warning::FactSet probe {url}: {exc}", file=sys.stderr)
                return None
    return None


def probe_historical_fridays(count, *, skip_dates=(), start_date=None, max_weeks_scan=None):
    """Fetch up to `count` historical Friday (or holiday Thursday) FactSet editions."""
    if count <= 0:
        return []
    skip = set(skip_dates)
    cur = start_date if isinstance(start_date, date) else _latest_friday()
    limit = max_weeks_scan if max_weeks_scan is not None else max(count * 2, count + 10)
    found = []
    for _ in range(limit):
        if len(found) >= count:
            break
        iso = cur.strftime("%Y-%m-%d")
        thu_iso = (cur - timedelta(days=1)).strftime("%Y-%m-%d")
        if iso not in skip and thu_iso not in skip:
            pdf_result = _fetch_edition_for_friday(cur)
            if pdf_result:
                final_url, pdf_bytes = pdf_result
                try:
                    brief = factset_weekly_brief(pdf_bytes, final_url)
                except (ValueError, KeyError, TypeError, AttributeError, zlib.error) as exc:
                    print(f"::warning::FactSet parse {iso}: {exc}", file=sys.stderr)
                else:
                    if brief["reportDate"] not in skip:
                        skip.add(brief["reportDate"])
                        found.append(brief)
        cur -= timedelta(days=7)
    return found


def probe_historical_years(years, *, skip_dates=(), max_workers=6, today_date=None):
    """Fetch all published Friday (or holiday Thursday) editions for the given years."""
    if not years:
        return []
    today = today_date or datetime.now(CN).date()
    skip = set(skip_dates)
    fridays = []
    seen_fridays = set()
    for year in sorted({int(y) for y in years}, reverse=True):
        d = date(year, 1, 1)
        d += timedelta(days=(4 - d.weekday()) % 7)
        while d.year == year and d <= today:
            iso = d.strftime("%Y-%m-%d")
            thu_iso = (d - timedelta(days=1)).strftime("%Y-%m-%d")
            if d not in seen_fridays and iso not in skip and thu_iso not in skip:
                seen_fridays.add(d)
                fridays.append(d)
            d += timedelta(days=7)
    if not fridays:
        return []

    def _worker(fri):
        pdf_result = _fetch_edition_for_friday(fri)
        if not pdf_result:
            return None
        final_url, pdf_bytes = pdf_result
        try:
            return factset_weekly_brief(pdf_bytes, final_url)
        except (ValueError, KeyError, TypeError, AttributeError, zlib.error) as exc:
            print(f"::warning::FactSet parse {fri.isoformat()}: {exc}", file=sys.stderr)
            return None

    found = []
    seen_dates = set(skip)
    with ThreadPoolExecutor(max_workers=max(1, int(max_workers))) as executor:
        for brief in executor.map(_worker, fridays):
            if not brief:
                continue
            rdate = brief["reportDate"]
            if rdate in seen_dates:
                continue
            seen_dates.add(rdate)
            found.append(brief)
    return found


def update_archive(
    output_path=ROOT / "data" / "factset.json",
    *,
    backfill=0,
    years=None,
    max_reports=MAX_REPORTS,
    now=None,
):
    """Fetch the latest FactSet weekly brief (and optional historical editions) and save atomically."""
    output_path = Path(output_path)
    existing = load_archive(output_path)
    has_archive_schema = False
    if output_path.exists():
        try:
            on_disk = json.loads(output_path.read_text(encoding="utf-8"))
            has_archive_schema = isinstance(on_disk, dict) and isinstance(on_disk.get("reports"), list)
        except (OSError, ValueError):
            has_archive_schema = False

    final_url, pdf_bytes = download_pdf(FACTSET_EARNINGS_INSIGHT)
    latest = factset_weekly_brief(pdf_bytes, final_url)
    incoming = [latest]

    if years:
        older = probe_historical_years(years, skip_dates={latest["reportDate"]})
        incoming.extend(older)
    elif backfill > 0:
        older = probe_historical_fridays(
            max(0, backfill - 1),
            skip_dates={latest["reportDate"]},
        )
        incoming.extend(older)

    merged = merge_reports(existing, incoming, max_reports=max_reports)
    if not merged:
        raise ValueError("No valid FactSet reports available")

    if output_path.exists() and has_archive_schema and merged == existing:
        print(f"FactSet archive unchanged: latest={merged[0]['reportDate']}, total={len(merged)}")
        return 0

    ts = (now or datetime.now(CN)).isoformat(timespec="seconds")
    snapshot = {
        "asOf": ts,
        "source": "FactSet Earnings Insight",
        "url": FACTSET_EARNINGS_INSIGHT,
        "cadence": "weekly",
        "maxReports": max_reports,
        "reports": merged,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    tmp.replace(output_path)
    print(f"Updated {output_path}: latest={merged[0]['reportDate']}, total={len(merged)}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fetch weekly FactSet Earnings Insight brief archive.")
    parser.add_argument("--backfill", type=int, default=0, help="Historical Friday editions to backfill (0 = latest only).")
    parser.add_argument("--years", type=int, nargs="+", default=None, help="Full calendar years to backfill (e.g. --years 2024 2025 2026).")
    parser.add_argument("--max-reports", type=int, default=MAX_REPORTS, help="Maximum reports retained in archive.")
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "factset.json", help="Output JSON archive path.")
    args = parser.parse_args(argv)
    return update_archive(
        args.output,
        backfill=max(0, args.backfill),
        years=args.years,
        max_reports=max(1, args.max_reports),
    )


if __name__ == "__main__":
    raise SystemExit(main())
