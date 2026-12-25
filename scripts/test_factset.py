import unittest
import zlib
from unittest.mock import patch

from factset import factset_weekly_brief
from valuation import (
    DANJUAN_PE_HISTORY,
    FACTSET_EARNINGS_INSIGHT,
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

    def test_active_season_scorecard_and_declines(self):
        season_pdf = _make_pdf(
            [
                "EARNINGS INSIGHT",
                "May 1, 2026",
                "Earnings Scorecard: For Q1 2026 (with 72% of S&P 500 companies reporting actual results), 78% of S&P 500 companies have reported a positive EPS surprise and 66% of S&P 500 companies have reported a positive revenue surprise.",
                "Earnings Surprise: For Q1 2026, companies are reporting earnings that are 8.4% above estimates.",
                "Valuation: The forward 12-month P/E ratio for the S&P 500 is 19.5.",
                "For Q2 2026, analysts are projecting earnings decline of 3.2% and revenue decline of 1.5%.",
                "The bottom-up target price for the S&P 500 is 5,400.00, which is 2.4% below the closing price of 5,532.80.",
            ]
        )
        brief = factset_weekly_brief(season_pdf)
        self.assertEqual(brief["reportDate"], "2026-05-01")
        self.assertEqual(brief["quarter"], "Q1 2026")
        sc = brief["metrics"]["scorecard"]
        self.assertEqual(sc["reportedPct"], 72)
        self.assertEqual(sc["epsBeatPct"], 78)
        self.assertEqual(sc["revBeatPct"], 66)
        self.assertEqual(sc["epsSurprisePct"], 8.4)
        self.assertEqual(brief["forwardEstimates"][0]["earnings"], -3.2)
        self.assertEqual(brief["forwardEstimates"][0]["revenue"], -1.5)
        self.assertEqual(brief["targets"]["upsidePct"], -2.4)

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

    def test_collect_populates_factset_out_single_download(self):
        def fake_json(url):
            if url == INVESCO_QQQ_API:
                raise OSError("skip")
            if url == DANJUAN_PE_HISTORY.format(code="NDX") or url == DANJUAN_PE_HISTORY.format(code="SP500"):
                raise OSError("skip")
            raise AssertionError(url)

        def fake_text(url):
            if url in (VANGUARD_VOO_ADVISORS, VANGUARD_VOO_INVESTOR, SSGA_DIA_URL, WORLDPERATIO_DOW_URL):
                raise OSError("skip")
            raise AssertionError(url)

        factset_out = {}
        with patch("valuation.download_json", side_effect=fake_json), \
             patch("valuation.download_text", side_effect=fake_text), \
             patch("valuation.download_bytes", return_value=("https://advantage.factset.com/EarningsInsight_121826A.pdf", self.full_pre_earnings_pdf)) as dl:
            payload, fresh = collect(None, factset_out=factset_out)

        self.assertEqual(dl.call_count, 1)
        self.assertEqual(fresh, 1)
        self.assertEqual(payload["etf"]["sp"]["forward"]["value"], 16.9)
        self.assertEqual(factset_out["brief"]["reportDate"], "2026-12-18")
        self.assertEqual(factset_out["brief"]["targets"]["targetPrice"], 9006.76)


if __name__ == "__main__":
    unittest.main()
