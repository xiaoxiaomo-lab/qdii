import unittest
from datetime import date
from unittest.mock import patch

from limits import collect, guangfa, nanfang


class LimitTests(unittest.TestCase):
    today = date(2026, 12, 17)
    nf = dict(fundCode="021000", fundName="南方纳斯达克100指数发起（QDII）I",
              sgStatus="1", remark="1、自2026年7月21日起，本基金I类份额的大额申购（含定投和转换转入）限额调整为200元。")
    gf = dict(CUSTTYPE="1", FUNDCODE="021778", MAX_ALLOT_BALA="200")

    def test_nanfang(self):
        self.assertEqual(nanfang(self.nf, self.today), 200)
        self.assertEqual(nanfang(dict(self.nf, sgStatus=0), self.today), 0)
        for change in ({"sgStatus": "2"}, {"remark": "100元起购"},
                       {"remark": self.nf["remark"].replace("I类", "A类")},
                       {"remark": self.nf["remark"].replace("2026", "2027")},
                       {"remark": self.nf["remark"] + "另有直销限制。"}):
            with self.assertRaises(ValueError):
                nanfang(dict(self.nf, **change), self.today)

    def test_guangfa(self):
        self.assertEqual(guangfa(self.gf, "021778"), 200)
        for change in ({"CUSTTYPE": "0"}, {"FUNDCODE": "270042"},
                       {"MAX_ALLOT_BALA": "--"}, {"MAX_ALLOT_BALA": "0"},
                       {"MAX_ALLOT_BALA": "99999999999"}):
            with self.assertRaises(ValueError):
                guangfa(dict(self.gf, **change), "021778")

    @patch("limits.download")
    def test_partial_outage(self, download):
        download.side_effect = [
            {"code": "ETS-5BP00000", "data": {"currentDate": "2026年12月17日",
                                               "fundlist": [self.nf]}},
            OSError("offline"), OSError("offline"), self.gf,
        ]
        with patch("sys.stderr"):
            self.assertEqual(collect(self.today), {"021000": 200, "021778": 200})
