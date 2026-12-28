import json
import tempfile
import unittest
import zlib
from datetime import date
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from factset import (
    MAX_REPORTS,
    factset_weekly_brief,
    forward_pe_from_brief,
    load_archive,
    merge_reports,
    probe_historical_years,
    update_archive,
)
from valuation import (
    DANJUAN_PE_HISTORY,
    INVESCO_QQQ_API,
    SSGA_DIA_URL,
    VANGUARD_VOO_ADVISORS,
    VANGUARD_VOO_INVESTOR,
    WORLDPERATIO_DOW_URL,
    collect,
)


def _make_pdf(*pages):
    chunks = [b"%PDF-1.4\n"]
    for idx, lines in enumerate(pages, 1):
        ops = ["BT"]
        y = 740
        for line in lines:
            esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"1 0 0 1 40 {y} Tm [({esc})] TJ")
            y -= 14
        ops.append("ET")
        stream = zlib.compress("\n".join(ops).encode("latin1"))
        chunks.append(f"{idx} 0 obj<</Length {len(stream)}>>stream\n".encode("latin1"))
        chunks.append(stream)
        chunks.append(b"\nendstream\n")
    chunks.append(b"%%EOF")
    return b"".join(chunks)


def _make_cmap_pdf():
    cmap_txt = (
        "/CIDInit /ProcSet findresource begin\n"
        "begincmap\n"
        "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
        "4 beginbfchar\n"
        "<00B3> <201C>\n"
        "<00B4> <201D>\n"
        "<0003> <0020>\n"
        "<001A> <0037>\n"
        "endbfchar\n"
        "1 beginbfrange\n"
        "<0030> <0030> <004D>\n"
        "endbfrange\n"
        "3 beginbfchar\n"
        "<0044> <0061>\n"
        "<004A> <0067>\n"
        "<0035> <0052>\n"
        "endbfchar\n"
        "endcmap\n"
    )
    cmap_stream = zlib.compress(cmap_txt.encode("latin1"))
    page_ops = "\n".join([
        "BT",
        "/F1 10 Tf 1 0 0 1 40 760 Tm [(EARNINGS INSIGHT)] TJ",
        "/F1 10 Tf 1 0 0 1 40 740 Tm [(November 20, 2026)] TJ",
        "/F1 10 Tf 1 0 0 1 40 720 Tm [(Valuation: The forward 12-month P/E ratio for the S&P 500 is 17.1.)] TJ",
        "/F1 10 Tf 1 0 0 1 40 690 Tm [(Topic of the Week)] TJ",
        "/F6 12 Tf 1 0 0 1 40 672 Tm [<00B300300044004A0003001A00B400030035>] TJ",
        "/F1 12 Tf 1 0 0 1 120 672 Tm [(eported Lower Earnings Growth Than Other 493)] TJ",
        "ET",
    ])
    page_stream = zlib.compress(page_ops.encode("latin1"))
    return (
        b"%PDF-1.4\n"
        b"1 0 obj<</Type/Font/Subtype/Type0/ToUnicode 2 0 R>>\nendobj\n"
        + f"2 0 obj<</Length {len(cmap_stream)}>>stream\n".encode("latin1")
        + cmap_stream
        + b"\nendstream\nendobj\n"
        b"3 0 obj<</Resources<</Font<</F6 1 0 R>>>>>>\nendobj\n"
        + f"4 0 obj<</Length {len(page_stream)}>>stream\n".encode("latin1")
        + page_stream
        + b"\nendstream\nendobj\n%%EOF"
    )


class FactSetBriefTests(unittest.TestCase):
    full_pre_earnings_pdf = _make_pdf(
        [
            "EARNINGS INSIGHT",
            "December 18, 2026",
            "The FactSet Earnings Insight report will not be published on December 25 and January 1. The next edition of the report will be published on January 8.",
            "Earnings Growth: For Q4 2026, the estimated (year-over-year) earnings growth rate for the S&P 500 is 29.1%.",
            "Earnings Revisions: On September 30, the estimated (year-over-year) earnings growth rate for the S&P 500 for Q3 2026 was 27.6%. Three sectors are expected to report higher earnings today (compared to September 30) due to upward revisions to EPS estimates.",
            "Earnings Guidance: For Q4 2026, 54 S&P 500 companies have issued negative EPS guidance and 59 S&P 500 companies have issued positive EPS guidance.",
            "Valuation: The forward 12-month P/E ratio for the S&P 500 is 16.9. This P/E ratio is below the 5-year average (19.7) and below the 10-year average (19.1).",
        ],
        [
            "EARNINGS INSIGHT",
            "Topic of the Week: 1",
            "S&P 500 CY 2027 Earnings Preview: Analysts Expect Earnings Growth of 16.4%",
            "Topic of the Week: 2",
            "Where Are Analysts Most Optimistic on Ratings for S&P 500 Companies Heading Into 2027?",
        ],
        [
            "EARNINGS INSIGHT",
            "Overview",
            "As of today, the S&P 500 is expected to report (year-over-year) earnings growth of 29.1%, compared to the estimated (year-over-year) earnings growth rate of 27.6% on September 30.",
            "As of today, the S&P 500 is expected to report (year-over-year) revenue growth of 14.6%, compared to the expectations for revenue growth of 12.2% on September 30.",
            "At this point in time, 113 companies in the index have issued EPS guidance for Q4 2026, Of these companies, 59 have issued positive EPS guidance and 54 have issued negative EPS guidance.",
            "The number of companies issuing positive EPS guidance is above the 5-year average of 42 and above the 10-year average of 40.",
            "The percentage of S&P 500 companies issuing positive EPS guidance for Q4 2026 is 52% (59 out of 113), which is also above the 5-year average of 40% and above the 10-year average of 41%.",
            "Earnings Growth: 29.1%",
            "The estimated (year-over-year) earnings growth rate for Q4 2026 is 29.1%, which is above the 5-year average earnings growth rate of 13.3% and above the 10-year average earnings growth rate of 12.6%.",
            "Four sectors are predicted to report double-digit growth, led by the Energy, Information Technology, and Materials sectors. On the other hand, the Industrials sector is the only sector projected to report a year-over-year decline in earnings.",
            "Revenue Growth: 14.6%",
            "The estimated (year-over-year) revenue growth rate for Q4 2026 is 14.6%, which is above the 5-year average revenue growth rate of 8.3% and above the 10-year average revenue growth rate of 7.0%.",
            "Five sectors are projected to report double-digit growth, led by the Information Technology, Energy, and Communication Services sectors.",
            "Net Profit Margin: 14.9%",
            "The estimated net profit margin for the S&P 500 for Q4 2026 is 14.9%, which is below margin of 15.1%, but above the year-ago net profit margin of 13.3% and above the 5-year average of 12.6%.",
        ],
        [
            "EARNINGS INSIGHT",
            "Forward Estimates & Valuation",
            "For Q4 2026, S&P 500 companies are expected to report year-over-year growth in earnings of 29.1% and year-over-year growth in revenues of 14.6%.",
            "For CY 2026, S&P 500 companies are expected to report year-over-year growth in earnings of 34.3% and year-over-year growth in revenues of 13.7%.",
            "For Q1 2027, analysts are projecting earnings growth of 20.5% and revenue growth of 12.7%.",
            "For Q2 2027, analysts are projecting earnings growth of 3.9% and revenue growth of 8.6%.",
            "For Q3 2027, analysts are projecting earnings growth of 19.9% and revenue growth of 8.4%.",
            "For Q4 2027, analysts are projecting earnings growth of 21.4% and revenue growth of 8.5%.",
            "For CY 2027, analysts are projecting earnings growth of 16.4% and revenue growth of 9.9%.",
            "It is also below the forward 12-month P/E ratio of 19.0 recorded at the end of the third quarter (September 30).",
            "At the sector level, the Consumer Discretionary (24.2) and Consumer Staples (22.6) sectors have the highest forward 12-month P/E ratios, while the Energy (11.6) and Financials (14.0) sectors have the lowest forward 12-month P/E ratios.",
            "The trailing 12-month P/E ratio is 22.6, which is below the 5-year average of 24.4 and below the 10-year average of 23.7.",
            "The bottom-up target price for the S&P 500 is 9,006.76, which is 25.2% above the closing price of 7,196.60.",
            "At the sector level, the Information Technology (+34.1%) and Communication Services (+29.0%) sectors are expected to see the largest price increases, as these sectors have the largest upside differences. On the other hand, the Consumer Staples (+12.5%) and Real Estate (+13.2%) sectors are expected to see the smallest price increases.",
            "Overall, there are 13,599 ratings on stocks in the S&P 500. Of these 13,599 ratings, 59.6% are Buy ratings, 35.7% are Hold ratings, and 4.7% are Sell ratings.",
            "The percentage of Buy ratings is above its 5-year (month-end) average of 56.0%.",
            "At the sector level, the Communication Services (72%), Information Technology (69%) sectors have the highest percentages of Buy ratings, while the Consumer Staples (47%) sector has the lowest percentage of Buy ratings.",
            "Companies Reporting Next Week: 1",
        ],
    )

    def test_full_pre_earnings_brief(self):
        url = "https://advantage.factset.com/hubfs/EarningsInsight_121826A.pdf"
        brief = factset_weekly_brief(self.full_pre_earnings_pdf, url)
        self.assertEqual(brief["reportDate"], "2026-12-18")
        self.assertEqual(brief["pdfUrl"], url)
        self.assertEqual(brief["quarter"], "Q4 2026")
        self.assertIn("December 25", brief["notice"])
        self.assertEqual(brief["reportingNextWeek"], 1)

        eg = brief["metrics"]["earningsGrowth"]
        self.assertEqual(eg["value"], 29.1)
        self.assertEqual(eg["basis"], "estimated")
        self.assertEqual(eg["avg5y"], 13.3)
        self.assertEqual(eg["avg10y"], 12.6)
        self.assertEqual(eg["startOfQuarter"], 27.6)

        rg = brief["metrics"]["revenueGrowth"]
        self.assertEqual(rg["value"], 14.6)
        self.assertEqual(rg["startOfQuarter"], 12.2)

        mg = brief["metrics"]["netProfitMargin"]
        self.assertEqual(mg["value"], 14.9)
        self.assertEqual(mg["yearAgo"], 13.3)
        self.assertEqual(mg["avg5y"], 12.6)

        gd = brief["metrics"]["guidance"]
        self.assertEqual(gd["positive"], 59)
        self.assertEqual(gd["negative"], 54)
        self.assertEqual(gd["total"], 113)
        self.assertEqual(gd["positivePct"], 52.0)
        self.assertEqual(gd["avg5yPositive"], 42)
        self.assertEqual(gd["avg10yPositive"], 40)

        val = brief["valuation"]
        self.assertEqual(val["forwardPe"], 16.9)
        self.assertEqual(val["forwardAvg5y"], 19.7)
        self.assertEqual(val["forwardAvg10y"], 19.1)
        self.assertEqual(val["forwardPrevQuarterEnd"], 19.0)
        self.assertEqual(val["trailingPe"], 22.6)
        self.assertEqual(val["trailingAvg5y"], 24.4)
        self.assertEqual(val["trailingAvg10y"], 23.7)
        self.assertEqual(val["highestPeSectors"][0]["name"], "Consumer Discretionary")
        self.assertEqual(val["lowestPeSectors"][0]["name"], "Energy")

        tgt = brief["targets"]
        self.assertEqual(tgt["targetPrice"], 9006.76)
        self.assertEqual(tgt["closingPrice"], 7196.6)
        self.assertEqual(tgt["upsidePct"], 25.2)
        self.assertEqual(tgt["topUpsideSectors"][0]["name"], "Information Technology")
        self.assertEqual(tgt["bottomUpsideSectors"][0]["name"], "Consumer Staples")

        rt = brief["ratings"]
        self.assertEqual(rt["total"], 13599)
        self.assertEqual(rt["buyPct"], 59.6)
        self.assertEqual(rt["holdPct"], 35.7)
        self.assertEqual(rt["sellPct"], 4.7)
        self.assertEqual(rt["buyAvg5y"], 56.0)
        self.assertEqual(rt["topBuySectors"][0]["name"], "Communication Services")
        self.assertEqual(rt["bottomBuySectors"][0]["name"], "Consumer Staples")

        self.assertEqual(len(brief["forwardEstimates"]), 7)
        self.assertEqual(brief["forwardEstimates"][0]["period"], "Q4 2026")
        self.assertEqual(brief["forwardEstimates"][-1]["period"], "CY 2027")

        self.assertEqual(
            brief["sectors"]["earningsGrowthLeaders"],
            ["Energy", "Information Technology", "Materials"],
        )
        self.assertEqual(brief["sectors"]["earningsDeclineSectors"], ["Industrials"])
        self.assertEqual(brief["sectors"]["epsRevisionUpCount"], 3)
        self.assertEqual(len(brief["topics"]), 2)

    def test_active_season_scorecard_and_parentheticals(self):
        season_pdf = _make_pdf(
            [
                "EARNINGS INSIGHT",
                "October 2, 2026",
                "Earnings Scorecard: For Q3 2026 (with 91% of S&P 500 companies reporting actual results), 84% of S&P 500 companies have reported a positive EPS surprise and 74% of S&P 500 companies has reported a positive revenue surprise.",
                "Earnings Revisions: On June 30, Q3 was 29.1%. Ten sectors are reporting (or have reported) higher earnings today.",
                "Valuation: The forward 12-month P/E ratio for the S&P 500 is 19.0.",
            ],
            [
                "EARNINGS INSIGHT",
                "Table of Contents",
                "Topic of the Week",
                "3",
            ],
            [
                "EARNINGS INSIGHT",
                "Topic of the Week",
                "S&P 500 Reporting Second-Highest Net Profit Margin",
                "In aggregate, companies are reporting earnings that are 3.1% above expectations.",
                "Earnings Growth: 31.9%",
                "The blended (year-over-year) earnings growth rate for Q3 2026 is 31.9%. If 31.9% is the actual growth rate, it marks a streak. Another sentence here. Three sectors are reporting double-digit growth, led by the Energy, Information Technology, and Materials sectors. On the other hand, the Health Care sector is the only sector reporting a year-over-year decline in earnings.",
                "For Q2 2026, analysts are projecting earnings decline of 3.2% and revenue decline of 1.5%.",
                "The bottom-up target price for the S&P 500 is 9,280.66 (based on Wednesday's estimated target prices), which is 21.3% above the (Wednesday) closing price of 7,651.54.",
                "Overall, there are 13,120 ratings on stocks in the S&P 500 (as of Wednesday). Of these 13,120 ratings, 59.9% are Buy ratings, 35.4% are Hold ratings, and 4.7% are Sell ratings.",
            ],
        )
        brief = factset_weekly_brief(season_pdf)
        self.assertEqual(brief["reportDate"], "2026-10-02")
        self.assertEqual(brief["quarter"], "Q3 2026")
        sc = brief["metrics"]["scorecard"]
        self.assertEqual(sc["reportedPct"], 91)
        self.assertEqual(sc["epsBeatPct"], 84)
        self.assertEqual(sc["revBeatPct"], 74)
        self.assertEqual(sc["epsSurprisePct"], 3.1)
        self.assertEqual(brief["forwardEstimates"][0]["earnings"], -3.2)
        self.assertEqual(brief["forwardEstimates"][0]["revenue"], -1.5)
        self.assertEqual(brief["targets"]["targetPrice"], 9280.66)
        self.assertEqual(brief["targets"]["closingPrice"], 7651.54)
        self.assertEqual(brief["ratings"]["total"], 13120)
        self.assertEqual(brief["sectors"]["epsRevisionUpCount"], 10)
        self.assertEqual(brief["sectors"]["earningsGrowthLeaders"], ["Energy", "Information Technology", "Materials"])
        self.assertEqual(brief["sectors"]["earningsDeclineSectors"], ["Health Care"])
        self.assertEqual(brief["topics"], [{"index": 1, "title": "S&P 500 Reporting Second-Highest Net Profit Margin"}])

    def test_cmap_hex_topic_decoding(self):
        brief = factset_weekly_brief(_make_cmap_pdf())
        self.assertEqual(brief["reportDate"], "2026-11-20")
        self.assertEqual(brief["valuation"]["forwardPe"], 17.1)
        self.assertEqual(
            brief["topics"],
            [{"index": 1, "title": '"Mag 7" Reported Lower Earnings Growth Than Other 493'}],
        )

    def test_minimal_and_invalid_pdfs(self):
        minimal = _make_pdf(
            ["January 8, 2027", "Valuation: The forward 12-month P/E ratio for the S&P 500 is 17.8."]
        )
        brief = factset_weekly_brief(minimal)
        self.assertEqual(brief["reportDate"], "2027-01-08")
        self.assertEqual(brief["valuation"]["forwardPe"], 17.8)
        self.assertNotIn("targets", brief)
        self.assertNotIn("ratings", brief)
        self.assertNotIn("forwardEstimates", brief)

        for bad in (
            _make_pdf(["No date here", "Valuation: The forward 12-month P/E ratio for the S&P 500 is 17.8."]),
            _make_pdf(["January 8, 2027", "No valuation line"]),
        ):
            with self.assertRaises(ValueError):
                factset_weekly_brief(bad)

    def test_merge_reports_and_update_archive_unchanged_skip(self):
        r1 = {"reportDate": "2026-12-04", "valuation": {"forwardPe": 17.5}}
        r2_old = {"reportDate": "2026-12-18", "valuation": {"forwardPe": 16.8}}
        r2_rev = {"reportDate": "2026-12-18", "valuation": {"forwardPe": 16.9, "forwardAvg5y": 19.7}}
        r3 = {"reportDate": "2026-12-11", "valuation": {"forwardPe": 16.6}}

        merged = merge_reports([r1, r2_old], [r3, r2_rev], max_reports=2)
        self.assertEqual([r["reportDate"] for r in merged], ["2026-12-18", "2026-12-11"])
        self.assertEqual(merged[0]["valuation"]["forwardPe"], 16.9)

        with tempfile.TemporaryDirectory() as tmpdir:
            out = Path(tmpdir) / "factset.json"
            with patch("factset.download_pdf", return_value=("https://advantage.factset.com/EarningsInsight_121826A.pdf", self.full_pre_earnings_pdf)):
                rc1 = update_archive(out, backfill=0)
            self.assertEqual(rc1, 0)
            raw1 = out.read_text(encoding="utf-8")
            data1 = json.loads(raw1)
            self.assertEqual(len(data1["reports"]), 1)
            self.assertEqual(data1["reports"][0]["reportDate"], "2026-12-18")
            self.assertEqual(load_archive(out)[0]["valuation"]["forwardPe"], 16.9)

            # Same report on a holiday Friday must skip rewriting the archive file
            with patch("factset.download_pdf", return_value=("https://advantage.factset.com/EarningsInsight_121826A.pdf", self.full_pre_earnings_pdf)), \
                 patch("builtins.print") as mock_print:
                rc2 = update_archive(out, backfill=0)
            self.assertEqual(rc2, 0)
            self.assertEqual(out.read_text(encoding="utf-8"), raw1)
            self.assertIn("unchanged", mock_print.call_args[0][0])

            # Legacy single-object JSON should load seamlessly via load_archive
            legacy_path = Path(tmpdir) / "legacy.json"
            legacy_path.write_text(json.dumps({"asOf": "2026-12-25T17:00:00+08:00", **r2_rev}), encoding="utf-8")
            legacy_loaded = load_archive(legacy_path)
            self.assertEqual(len(legacy_loaded), 1)
            self.assertNotIn("asOf", legacy_loaded[0])
            self.assertEqual(forward_pe_from_brief(legacy_loaded[0])["value"], 16.9)

    def test_collect_reuses_factset_archive_without_downloading(self):
        def fake_json(url):
            if url in (INVESCO_QQQ_API, DANJUAN_PE_HISTORY.format(code="NDX"), DANJUAN_PE_HISTORY.format(code="SP500")):
                raise OSError("skip")
            raise AssertionError(url)

        def fake_text(url):
            if url in (VANGUARD_VOO_ADVISORS, VANGUARD_VOO_INVESTOR, SSGA_DIA_URL, WORLDPERATIO_DOW_URL):
                raise OSError("skip")
            raise AssertionError(url)

        archive_reports = [
            {
                "reportDate": "2026-12-18",
                "url": "https://advantage.factset.com/earningsinsight",
                "valuation": {"forwardPe": 16.9, "forwardAvg5y": 19.7, "forwardAvg10y": 19.1},
            }
        ]
        with patch("sys.stderr"), \
             patch("valuation.download_json", side_effect=fake_json), \
             patch("valuation.download_text", side_effect=fake_text), \
             patch("valuation.download_bytes") as dl:
            payload, fresh = collect(None, factset_reports=archive_reports)

        self.assertEqual(dl.call_count, 0)
        self.assertEqual(fresh, 1)
        self.assertEqual(payload["etf"]["sp"]["forward"]["value"], 16.9)
        self.assertEqual(payload["etf"]["sp"]["forward"]["asOf"], "2026-12-18")
        self.assertEqual(payload["etf"]["sp"]["forward"]["avg5y"], 19.7)

    def test_collect_populates_factset_out_single_download(self):
        def fake_json(url):
            if url in (INVESCO_QQQ_API, DANJUAN_PE_HISTORY.format(code="NDX"), DANJUAN_PE_HISTORY.format(code="SP500")):
                raise OSError("skip")
            raise AssertionError(url)

        def fake_text(url):
            if url in (VANGUARD_VOO_ADVISORS, VANGUARD_VOO_INVESTOR, SSGA_DIA_URL, WORLDPERATIO_DOW_URL):
                raise OSError("skip")
            raise AssertionError(url)

        factset_out = {}
        with patch("sys.stderr"), \
             patch("valuation.download_json", side_effect=fake_json), \
             patch("valuation.download_text", side_effect=fake_text), \
             patch("valuation.download_bytes", return_value=("https://advantage.factset.com/EarningsInsight_121826A.pdf", self.full_pre_earnings_pdf)) as dl:
            payload, fresh = collect(None, factset_out=factset_out)

        self.assertEqual(dl.call_count, 1)
        self.assertEqual(fresh, 1)
        self.assertEqual(payload["etf"]["sp"]["forward"]["value"], 16.9)
        self.assertEqual(factset_out["brief"]["reportDate"], "2026-12-18")
        self.assertEqual(factset_out["brief"]["targets"]["targetPrice"], 9006.76)

    def test_uncompressed_per_page_cmaps_and_decline_metrics(self):
        # Font A maps <0001> -> "E" (page 1 /F2), Font B maps <0001> -> "Q" (page 2 /F2)
        cmap_a = (
            b"/CIDInit /ProcSet findresource begin begincmap "
            b"1 beginbfchar <0001> <0045> endbfchar endcmap"
        )
        cmap_b = (
            b"/CIDInit /ProcSet findresource begin begincmap "
            b"1 beginbfchar <0001> <0051> endbfchar endcmap"
        )
        p1_stream = zlib.compress(
            b"BT "
            b"/F2 10 Tf 1 0 0 1 40 760 Tm [<0001>] TJ (ARNINGS INSIGHT) Tj "
            b"1 0 0 1 40 740 Tm (January 19, 2024) Tj "
            b"1 0 0 1 40 720 Tm (Valuation: The forward 12-month P/E ratio for the S&P 500 is 19.5.) Tj "
            b"1 0 0 1 40 700 Tm (Earnings Decline: For Q4 2023, the blended \\(year-over-year\\) earnings decline for the S&P 500 is -1.7%.) Tj "
            b"1 0 0 1 40 680 Tm (Revenue Decline: For Q4 2023, the blended \\(year-over-year\\) revenue decline for the S&P 500 is -0.8%.) Tj "
            b"ET"
        )
        p2_stream = zlib.compress(
            b"BT "
            b"/F1 10 Tf 1 0 0 1 40 760 Tm (EARNINGS INSIGHT) Tj "
            b"1 0 0 1 40 740 Tm (Earnings Decline: -1.7% The blended \\(year-over-year\\) earnings decline for Q4 2023 is -1.7%, which is below the 5-year average of 9.5% and below the 10-year average of 8.4%.) Tj "
            b"/F2 10 Tf 1 0 0 1 40 720 Tm (Topic of the Week: 1) Tj "
            b"1 0 0 1 40 700 Tm [<0001>] TJ (4 Earnings Snapshot) Tj "
            b"ET"
        )
        pdf = (
            b"%PDF-1.7\n"
            b"1 0 obj<</Type/Catalog/Pages 2 0 R>>\nendobj\n"
            b"2 0 obj<</Type/Pages/Count 2/Kids [3 0 R 4 0 R]>>\nendobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/Resources 5 0 R/Contents [6 0 R]>>\nendobj\n"
            b"4 0 obj<</Type/Page/Parent 2 0 R/Resources 7 0 R/Contents 8 0 R>>\nendobj\n"
            b"5 0 obj<</Font<</F2 9 0 R>>>>\nendobj\n"
            + f"6 0 obj<</Filter/FlateDecode/Length {len(p1_stream)}>>stream\n".encode("latin1")
            + p1_stream
            + b"\nendstream\nendobj\n"
            b"7 0 obj<</Font<</F2 11 0 R>>>>\nendobj\n"
            + f"8 0 obj<</Filter/FlateDecode/Length {len(p2_stream)}>>stream\n".encode("latin1")
            + p2_stream
            + b"\nendstream\nendobj\n"
            b"9 0 obj<</Type/Font/Subtype/Type0/ToUnicode 10 0 R>>\nendobj\n"
            + f"10 0 obj<</Length {len(cmap_a)}>>stream\n".encode("latin1")
            + cmap_a
            + b"\nendstream\nendobj\n"
            b"11 0 obj<</Type/Font/Subtype/Type0/ToUnicode 12 0 R>>\nendobj\n"
            + f"12 0 obj<</Length {len(cmap_b)}>>stream\n".encode("latin1")
            + cmap_b
            + b"\nendstream\nendobj\n%%EOF"
        )
        brief = factset_weekly_brief(pdf)
        self.assertEqual(brief["reportDate"], "2024-01-19")
        self.assertEqual(brief["valuation"]["forwardPe"], 19.5)
        self.assertEqual(brief["metrics"]["earningsGrowth"]["value"], -1.7)
        self.assertEqual(brief["metrics"]["earningsGrowth"]["avg5y"], 9.5)
        self.assertEqual(brief["metrics"]["revenueGrowth"]["value"], -0.8)
        self.assertEqual(brief["topics"], [{"index": 1, "title": "Q4 Earnings Snapshot"}])

    def test_technical_issue_missing_valuation_and_collect_fallback(self):
        no_val_pdf = _make_pdf([
            "EARNINGS INSIGHT",
            "December 20, 2024",
            "Earnings Growth: For Q4 2024, the estimated (year-over-year) earnings growth rate for the S&P 500 is 11.9%.",
        ])
        brief = factset_weekly_brief(no_val_pdf, "https://advantage.factset.com/EarningsInsight_122024A.pdf")
        self.assertEqual(brief["reportDate"], "2024-12-20")
        self.assertEqual(brief["valuation"], {})
        self.assertEqual(brief["metrics"]["earningsGrowth"]["value"], 11.9)
        with self.assertRaises(ValueError):
            forward_pe_from_brief(brief)

        valid_prev = {
            "reportDate": "2024-12-13",
            "url": "https://advantage.factset.com/earningsinsight",
            "valuation": {"forwardPe": 21.6, "forwardAvg5y": 19.7, "forwardAvg10y": 18.1},
        }
        def fake_json(url):
            raise OSError("skip")
        def fake_text(url):
            raise OSError("skip")
        with patch("sys.stderr"), \
             patch("valuation.download_json", side_effect=fake_json), \
             patch("valuation.download_text", side_effect=fake_text), \
             patch("valuation.download_bytes") as dl:
            payload, fresh = collect(None, factset_reports=[brief, valid_prev])
        self.assertEqual(dl.call_count, 0)
        self.assertEqual(fresh, 1)
        self.assertEqual(payload["etf"]["sp"]["forward"]["value"], 21.6)
        self.assertEqual(payload["etf"]["sp"]["forward"]["asOf"], "2024-12-13")

    def test_probe_historical_years_thursday_fallback_and_max_reports(self):
        self.assertEqual(MAX_REPORTS, 260)
        thu_pdf = _make_pdf([
            "EARNINGS INSIGHT",
            "April 2, 2026",
            "Valuation: The forward 12-month P/E ratio for the S&P 500 is 20.1.",
        ])
        calls = []
        def fake_download(url):
            calls.append(url)
            if "040226.pdf" in url:
                return url, thu_pdf
            raise HTTPError(url, 404, "Not Found", None, None)

        with patch("factset.download_pdf", side_effect=fake_download):
            found = probe_historical_years([2026], max_workers=2, today_date=date(2026, 4, 10))
        self.assertTrue(any("040326.pdf" in u for u in calls))
        self.assertEqual([b["reportDate"] for b in found], ["2026-04-02"])
        self.assertEqual(found[0]["valuation"]["forwardPe"], 20.1)

    def test_new_year_stale_quarter_typo_correction(self):
        jan26_pdf = _make_pdf(
            [
                "EARNINGS INSIGHT",
                "January 16, 2026",
                "Earnings Growth: For Q4 2025, the blended (year-over-year) earnings growth rate for the S&P 500 is 8.2%.",
                "Valuation: The forward 12-month P/E ratio for the S&P 500 is 22.0.",
            ],
            [
                "EARNINGS INSIGHT",
                "Earnings Growth: 8.2% The blended (year-over-year) earnings growth rate for Q4 2024 is 8.2%, which is below the 5-year average of 15.9% and below the 10-year average of 9.9%.",
            ],
        )
        brief26 = factset_weekly_brief(jan26_pdf)
        self.assertEqual(brief26["reportDate"], "2026-01-16")
        self.assertEqual(brief26["quarter"], "Q4 2025")
        self.assertEqual(brief26["metrics"]["earningsGrowth"]["quarter"], "Q4 2025")
        self.assertEqual(brief26["metrics"]["earningsGrowth"]["value"], 8.2)

        mar25_pdf = _make_pdf(
            [
                "EARNINGS INSIGHT",
                "March 7, 2025",
                "Earnings Growth: For Q1 2025, the estimated (year-over-year) earnings growth rate for the S&P 500 is 7.3%.",
                "Valuation: The forward 12-month P/E ratio for the S&P 500 is 20.7.",
            ],
            [
                "EARNINGS INSIGHT",
                "Earnings Growth: 7.3% The estimated (year-over-year) earnings growth rate for Q1 2025 is 7.3%, which is below the 5-year average of 10.4% and below the 10-year average of 8.5%.",
                "Net Profit Margin: 12.1% The estimated net profit margin for the S&P 500 for Q1 2024 is 12.1%, which is above the year-ago net profit margin of 11.8% and above the 5-year average of 11.6%.",
            ],
        )
        brief25 = factset_weekly_brief(mar25_pdf)
        self.assertEqual(brief25["reportDate"], "2025-03-07")
        self.assertEqual(brief25["metrics"]["earningsGrowth"]["quarter"], "Q1 2025")
        self.assertEqual(brief25["metrics"]["netProfitMargin"]["quarter"], "Q1 2025")


if __name__ == "__main__":
    unittest.main()
