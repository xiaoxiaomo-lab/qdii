import unittest
import zlib
from unittest.mock import patch

from valuation import (
    DANJUAN_PE_HISTORY,
    FACTSET_EARNINGS_INSIGHT,
    INVESCO_QQQ_API,
    INVESCO_QQQ_URL,
    SSGA_DIA_URL,
    VANGUARD_VOO_ADVISORS,
    VANGUARD_VOO_INVESTOR,
    WORLDPERATIO_DOW_URL,
    collect,
    danjuan_history,
    factset_sp500_forward_pe,
    invesco_qqq,
    ssga_dia,
    vanguard_voo_advisors,
    vanguard_voo_investor,
    worldperatio_dow_history,
)


def _make_factset_pdf(*lines):
    ops = ["BT"]
    y = 700
    for line in lines:
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"1 0 0 1 40 {y} Tm [({escaped})] TJ")
        y -= 14
    ops.append("ET")
    stream = zlib.compress("\n".join(ops).encode("latin1"))
    return b"%PDF-1.4\n1 0 obj<</Length 99>>stream\n" + stream + b"\nendstream\n%%EOF"


class ValuationTests(unittest.TestCase):
    valid_qqq = {
        "cusip": "46090E103",
        "effectiveDate": "2026-11-30",
        "priceToEarningsRatio": 25.755078,
        "forwardPriceToEarningsRatio": 22.149757,
        "priceToBookRatio": 8.318901,
    }

    valid_voo_advisors = (
        "<script>"
        'window.__PORTFOLIO_STATISTICS__ = {"effectiveDate":"2026-11-30","CSTOCK":506};'
        "</script>"
        "<script>"
        'window.__FUNDAMENTALS_DATA__ = {"peRatio":{"value":"22.5253400000"},"pbRatio":{"value":"4.9375200000"}};'
        "</script>"
    )

    valid_voo_investor_html = (
        '&#34;priceEarningsRatioDate&#34;:&#34;11/30/2026&#34;,'
        '&#34;priceEarningsRatio&#34;:&#34;22.5x&#34;,'
        '&#34;priceBookRatio&#34;:&#34;4.9x&#34;'
    )

    valid_dia_html = """
    <html><body>
      <h1>DIA: State Street SPDR Dow Jones Industrial Average ETF Trust</h1>
      <section data-fundComponent="true">
        <h2 class="comp-title">Fund Characteristics <span class="date">as of Dec 15 2026</span></h2>
        <table class="tb-keyvalue"><tbody>
          <tr>
            <th class="label">Price/Book Ratio <span class="info"><div class="info-data"><p>weighted harmonic avg</p></div></span></th>
            <td class="data">4.85</td>
          </tr>
          <tr>
            <th class="label">Price/Earnings Ratio FY1 <span class="info"><div class="info-data"><p>forecasted 1Y EPS</p></div></span></th>
            <td class="data">17.31</td>
          </tr>
        </tbody></table>
      </section>
      <section data-fundComponent="true">
        <h2 class="comp-title">Index Characteristics <span class="date">as of Dec 15 2026</span></h2>
        <table class="tb-keyvalue"><tbody>
          <tr><th class="label">Price/Earnings</th><td class="data">18.76</td></tr>
          <tr><th class="label">Price/Earnings Ratio FY1</th><td class="data">17.31</td></tr>
        </tbody></table>
      </section>
    </body></html>
    """

    valid_factset_pdf = _make_factset_pdf(
        "December 11, 2026",
        "Valuation: The forward 12-month P/E ratio for the S&P 500 is 16.6. "
        "This P/E ratio is below the 5-year average (19.7) and below the 10-year average (19.1).",
    )

    @staticmethod
    def _danjuan_payload(n=55):
        # 2016-12-16 00:00:00+08:00 = 1481817600000; 2026-12-16 00:00:00+08:00 = 1797350400000
        day_ms = 86_400_000
        points = [{"ts": 1481817600000 + i * day_ms, "pe": 20.0 + i * 0.1} for i in range(n - 1)]
        points.append({"ts": 1797350400000, "pe": 24.0})
        points.append({"ts": 1797350400000, "pe": 24.2535})
        return {"result_code": 0, "data": {"index_eva_pe_growths": points}}

    @staticmethod
    def _worldperatio_dow_html(months=132, calc_text="16 December 2026"):
        # Ending on Dec 2026 (JS month 11) so last_year - 10 = 2016 -> >= 2016-01-01 keeps 132 months when months=132+
        pts = []
        base_year = 2026 - (months - 1) // 12
        start_idx = (2026 * 12 + 11) - (months - 1)
        for i in range(months):
            idx = start_idx + i
            y, mo0 = divmod(idx, 12)
            pts.append(f"[Date.UTC({y}, {mo0}, 1),{15.0 + (i % 10) * 0.5:.4f}]")
        # Append unsorted/duplicate check point for last month
        if months >= 2:
            pts.append(f"[Date.UTC(2026, 11, 1),18.5893]")
        _ = base_year
        return (
            "<html><body><h1>Dow Jones Index: current P/E Ratio</h1>"
            f"<p>calculated on <strong>{calc_text}</strong>.</p>"
            f"<script>detailPE_data = [{','.join(pts)},];</script></body></html>"
        )

    def test_invesco_qqq(self):
        parsed = invesco_qqq(self.valid_qqq)
        self.assertEqual(parsed["ticker"], "QQQ")
        self.assertEqual(parsed["source"], "Invesco")
        self.assertEqual(parsed["asOf"], "2026-11-30")
        self.assertEqual(parsed["pe"], 25.76)
        self.assertEqual(parsed["forwardPe"], 22.15)
        self.assertEqual(
            parsed["forward"],
            {
                "value": 22.15,
                "asOf": "2026-11-30",
                "source": "Invesco",
                "basis": "QQQ",
                "url": INVESCO_QQQ_URL,
            },
        )
        self.assertEqual(parsed["pb"], 8.32)

        for bad in (
            dict(self.valid_qqq, cusip="WRONG"),
            dict(self.valid_qqq, effectiveDate="11-30-2026"),
            dict(self.valid_qqq, priceToEarningsRatio=None),
            dict(self.valid_qqq, priceToEarningsRatio=0),
            dict(self.valid_qqq, priceToEarningsRatio=-5),
            dict(self.valid_qqq, priceToEarningsRatio=999),
        ):
            with self.assertRaises((ValueError, KeyError)):
                invesco_qqq(bad)

    def test_vanguard_voo_advisors(self):
        parsed = vanguard_voo_advisors(self.valid_voo_advisors)
        self.assertEqual(parsed["ticker"], "VOO")
        self.assertEqual(parsed["source"], "Vanguard")
        self.assertEqual(parsed["asOf"], "2026-11-30")
        self.assertEqual(parsed["pe"], 22.53)
        self.assertEqual(parsed["pb"], 4.94)

        for bad in (
            "<html>no data</html>",
            self.valid_voo_advisors.replace("2026-11-30", "invalid-date"),
            self.valid_voo_advisors.replace("22.5253400000", "900"),
            self.valid_voo_advisors.replace("22.5253400000", "0"),
        ):
            with self.assertRaises((ValueError, KeyError)):
                vanguard_voo_advisors(bad)

    def test_vanguard_voo_investor(self):
        parsed = vanguard_voo_investor(self.valid_voo_investor_html)
        self.assertEqual(parsed["ticker"], "VOO")
        self.assertEqual(parsed["asOf"], "2026-11-30")
        self.assertEqual(parsed["pe"], 22.5)
        self.assertEqual(parsed["pb"], 4.9)

        for bad in (
            "<html>missing</html>",
            self.valid_voo_investor_html.replace("22.5x", "--"),
            self.valid_voo_investor_html.replace("11/30/2026", "2026/11/30"),
        ):
            with self.assertRaises(ValueError):
                vanguard_voo_investor(bad)

    def test_factset_sp500_forward_pe(self):
        parsed = factset_sp500_forward_pe(self.valid_factset_pdf)
        self.assertEqual(
            parsed,
            {
                "value": 16.6,
                "asOf": "2026-12-11",
                "source": "FactSet",
                "basis": "S&P 500",
                "url": FACTSET_EARNINGS_INSIGHT,
                "avg5y": 19.7,
                "avg10y": 19.1,
            },
        )

        # Variant with parenthetical note and "but above"
        variant_pdf = _make_factset_pdf(
            "April 2, 2026",
            "Valuation: The forward 12-month P/E ratio for the S&P 500 is 19.8 "
            "(based on Wednesday's closing price and forward EPS). "
            "This P/E ratio is below the 5-year average (19.9) but above the 10-year average (18.9).",
        )
        p2 = factset_sp500_forward_pe(variant_pdf)
        self.assertEqual(p2["asOf"], "2026-04-02")
        self.assertEqual(p2["value"], 19.8)
        self.assertEqual(p2["avg5y"], 19.9)
        self.assertEqual(p2["avg10y"], 18.9)

        # Filename date fallback when text omits date
        nodate_pdf = _make_factset_pdf(
            "Valuation: The forward 12-month P/E ratio for the S&P 500 is 17.5."
        )
        p3 = factset_sp500_forward_pe(
            nodate_pdf, "https://advantage.factset.com/.../EarningsInsight_120426.pdf"
        )
        self.assertEqual(p3["asOf"], "2026-12-04")
        self.assertEqual(p3["value"], 17.5)
        self.assertNotIn("avg5y", p3)

        # Reject missing valuation text, missing date, or out-of-range PE
        for bad_pdf, bad_url in (
            (_make_factset_pdf("December 11, 2026", "No valuation here"), ""),
            (nodate_pdf, "https://advantage.factset.com/EarningsInsight_999999.pdf"),
            (_make_factset_pdf("December 11, 2026", "Valuation: The forward 12-month P/E ratio for the S&P 500 is 950."), ""),
        ):
            with self.assertRaises(ValueError):
                factset_sp500_forward_pe(bad_pdf, bad_url)

    def test_danjuan_history(self):
        parsed = danjuan_history(self._danjuan_payload(55))
        self.assertEqual(parsed["source"], "蛋卷基金")
        self.assertEqual(parsed["series"][0], ["2016-12-16", 20.0])
        self.assertEqual(parsed["series"][-1], ["2026-12-16", 24.25])
        self.assertEqual(parsed["asOf"], "2026-12-16")
        self.assertEqual(parsed["pe"], 24.25)
        dates = [d for d, _ in parsed["series"]]
        self.assertEqual(dates, sorted(set(dates)))
        self.assertEqual(len(dates), 55)

        with self.assertRaises(ValueError):
            danjuan_history({"result_code": 1, "data": {}})
        with self.assertRaises(ValueError):
            danjuan_history(self._danjuan_payload(20))

    def test_ssga_dia(self):
        parsed = ssga_dia(self.valid_dia_html)
        self.assertEqual(parsed["ticker"], "DIA")
        self.assertEqual(parsed["source"], "State Street")
        self.assertEqual(parsed["asOf"], "2026-12-15")
        self.assertEqual(parsed["pe"], 18.76)
        self.assertEqual(parsed["forwardPe"], 17.31)
        self.assertEqual(
            parsed["forward"],
            {
                "value": 17.31,
                "asOf": "2026-12-15",
                "source": "State Street",
                "basis": "DIA",
                "url": SSGA_DIA_URL,
            },
        )
        self.assertEqual(parsed["pb"], 4.85)

        for bad in (
            "<html>wrong fund</html>",
            self.valid_dia_html.replace("Price/Earnings<", "Other<"),
            self.valid_dia_html.replace("Dec 15 2026", "BadDate"),
            self.valid_dia_html.replace(">18.76<", ">950<"),
        ):
            with self.assertRaises(ValueError):
                ssga_dia(bad)

    def test_worldperatio_dow_history(self):
        parsed = worldperatio_dow_history(self._worldperatio_dow_html(150))
        self.assertEqual(parsed["source"], "WorldPERatio")
        self.assertEqual(parsed["basis"], "DIA/道指口径")
        self.assertEqual(parsed["asOf"], "2026-12-16")
        self.assertEqual(parsed["pe"], 18.59)
        self.assertEqual(parsed["series"][0][0], "2016-01-01")
        self.assertEqual(parsed["series"][-1], ["2026-12-16", 18.59])
        self.assertEqual(len(parsed["series"]), 132)
        dates = [d for d, _ in parsed["series"]]
        self.assertEqual(dates, sorted(set(dates)))

        for bad in (
            "<html>Dow Jones without chart</html>",
            "<html>Other page <script>detailPE_data = [];</script></html>",
            self._worldperatio_dow_html(40),
        ):
            with self.assertRaises(ValueError):
                worldperatio_dow_history(bad)

    @patch("valuation.download_bytes")
    @patch("valuation.download_text")
    @patch("valuation.download_json")
    def test_collect_partial_outage_and_fallback(self, mock_json, mock_text, mock_bytes):
        ndx_hist = self._danjuan_payload(55)
        sp_hist = self._danjuan_payload(56)
        dow_hist_html = self._worldperatio_dow_html(140)

        def json_side_effect(url):
            if url == INVESCO_QQQ_API:
                raise OSError("Invesco timeout")
            if url == DANJUAN_PE_HISTORY.format(code="NDX"):
                return ndx_hist
            if url == DANJUAN_PE_HISTORY.format(code="SP500"):
                return sp_hist
            raise AssertionError(f"Unexpected JSON URL: {url}")

        def text_side_effect(url):
            if url == VANGUARD_VOO_ADVISORS:
                raise OSError("Advisors 503")
            if url == VANGUARD_VOO_INVESTOR:
                return self.valid_voo_investor_html
            if url == SSGA_DIA_URL:
                return self.valid_dia_html
            if url == WORLDPERATIO_DOW_URL:
                raise OSError("WorldPERatio timeout")
            raise AssertionError(f"Unexpected text URL: {url}")

        mock_json.side_effect = json_side_effect
        mock_text.side_effect = text_side_effect
        mock_bytes.return_value = (
            "https://advantage.factset.com/.../EarningsInsight_121126.pdf",
            self.valid_factset_pdf,
        )

        prev_dow_hist = worldperatio_dow_history(dow_hist_html)
        previous = {
            "etf": {
                "ndx": {
                    "ticker": "QQQ",
                    "source": "Invesco",
                    "asOf": "2026-10-31",
                    "pe": 25.1,
                }
            },
            "history": {"dow": prev_dow_hist},
        }

        with patch("sys.stderr"):
            payload, fresh_count = collect(previous)

        self.assertEqual(fresh_count, 5)
        self.assertEqual(payload["etf"]["ndx"], previous["etf"]["ndx"])
        self.assertEqual(payload["etf"]["sp"]["pe"], 22.5)
        self.assertEqual(payload["etf"]["sp"]["url"], VANGUARD_VOO_INVESTOR)
        self.assertEqual(payload["etf"]["sp"]["forward"]["value"], 16.6)
        self.assertEqual(payload["etf"]["dow"]["pe"], 18.76)
        self.assertEqual(payload["etf"]["dow"]["forward"]["value"], 17.31)
        self.assertEqual(len(payload["history"]["ndx"]["series"]), 55)
        self.assertEqual(len(payload["history"]["sp"]["series"]), 56)
        self.assertEqual(payload["history"]["dow"], prev_dow_hist)

    @patch("valuation.download_bytes")
    @patch("valuation.download_text")
    @patch("valuation.download_json")
    def test_collect_independent_factset_and_vanguard_outages(self, mock_json, mock_text, mock_bytes):
        ndx_hist = self._danjuan_payload(55)
        sp_hist = self._danjuan_payload(56)
        dow_hist_html = self._worldperatio_dow_html(140)
        mock_json.side_effect = lambda u: (
            self.valid_qqq if u == INVESCO_QQQ_API
            else ndx_hist if "NDX" in u
            else sp_hist
        )

        def make_text_side_effect(voo_fail=False):
            def _fn(url):
                if url == VANGUARD_VOO_ADVISORS:
                    if voo_fail:
                        raise OSError("Vanguard offline")
                    return self.valid_voo_advisors
                if url == VANGUARD_VOO_INVESTOR:
                    raise OSError("Vanguard offline")
                if url == SSGA_DIA_URL:
                    return self.valid_dia_html
                if url == WORLDPERATIO_DOW_URL:
                    return dow_hist_html
                raise AssertionError(f"Unexpected text URL: {url}")
            return _fn

        prev_fwd = {
            "value": 17.5,
            "asOf": "2026-12-04",
            "source": "FactSet",
            "basis": "S&P 500",
            "url": FACTSET_EARNINGS_INSIGHT,
        }
        previous = {
            "etf": {
                "sp": {
                    "ticker": "VOO",
                    "source": "Vanguard",
                    "url": VANGUARD_VOO_ADVISORS,
                    "asOf": "2026-10-31",
                    "pe": 21.8,
                    "forward": prev_fwd,
                }
            },
            "history": {},
        }

        # Case 1: FactSet fails while Vanguard succeeds -> keeps old forward on fresh VOO
        mock_text.side_effect = make_text_side_effect(voo_fail=False)
        mock_bytes.side_effect = OSError("FactSet 503")
        with patch("sys.stderr"):
            p1, fresh1 = collect(previous)
        self.assertEqual(fresh1, 6)
        self.assertEqual(p1["etf"]["sp"]["pe"], 22.53)
        self.assertEqual(p1["etf"]["sp"]["forward"], prev_fwd)
        self.assertEqual(p1["etf"]["dow"]["pe"], 18.76)
        self.assertEqual(len(p1["history"]["dow"]["series"]), 132)

        # Case 2: Vanguard fails while FactSet succeeds -> keeps old VOO PE, updates FactSet forward
        mock_text.side_effect = make_text_side_effect(voo_fail=True)
        mock_bytes.side_effect = None
        mock_bytes.return_value = ("https://advantage.factset.com/.../EarningsInsight_121126.pdf", self.valid_factset_pdf)
        with patch("sys.stderr"):
            p2, fresh2 = collect(previous)
        self.assertEqual(fresh2, 6)
        self.assertEqual(p2["etf"]["sp"]["pe"], 21.8)
        self.assertEqual(p2["etf"]["sp"]["forward"]["value"], 16.6)
        self.assertEqual(p2["etf"]["dow"]["pe"], 18.76)

