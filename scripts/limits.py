"""Generate the static Pages snapshot using only public, per-share fund data."""
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
CN = timezone(timedelta(hours=8))
NF = "https://www.nffund.com/nfwebApi/customer/subscriptionAndRedemptionStatus"
GF = "https://www.gffunds.com.cn/api/v1/funds/fund-person-limit.shtml?fundcode="
NF_CLASSES = {"016452": "A", "016453": "C", "021000": "I"}
GF_CODES = ("270042", "006479", "021778")


def download(url, *, post=False):
    request = Request(url, data=b"" if post else None, headers={
        "User-Agent": "QDII-quotas/1.0 (+https://github.com/xiaoxiaomo-lab/qdii)",
        "Accept": "application/json",
    })
    for attempt in range(3):
        try:
            with urlopen(request, timeout=12) as response:
                return json.loads(response.read(5_000_000).decode("utf-8-sig"))
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def yuan(value):
    # Reject placeholders, unusually large sentinels, decimals and foreign currencies.
    text = str(value)
    if not re.fullmatch(r"[1-9][0-9]{0,7}(?:\.0+)?", text):
        raise ValueError("Unrecognised limit")
    return int(text.split(".")[0])


def guangfa(data, code):
    if data.get("FUNDCODE") != code or data.get("CUSTTYPE") != "1":
        raise ValueError("Unexpected share or investor type")
    return yuan(data["MAX_ALLOT_BALA"])


def nanfang(row, today):
    share = NF_CLASSES[row["fundCode"]]
    if not row["fundName"].endswith("纳斯达克100指数发起（QDII）" + share):
        raise ValueError("Unexpected fund name")
    if str(row["sgStatus"]) == "0":
        return 0
    if str(row["sgStatus"]) != "1":
        raise ValueError("Unknown subscription status")
    # Only the known, unambiguous CNY limit sentence is accepted. Never parse
    # just the first number (dates and index names also contain digits).
    remark = re.sub(r"\s+", "", row["remark"])
    match = re.fullmatch(
        rf"1、自(\d{{4}}年\d{{1,2}}月\d{{1,2}}日)起，本基金{share}类份额的大额申购"
        r"（含定投和转换转入）限额调整为([0-9]+)元。"
        r"(?:2、本基金仅开放与部分基金之间的转换业务，具体名单：[^。]+。)?",
        remark,
    )
    if not match or datetime.strptime(match[1], "%Y年%m月%d日").date() > today:
        raise ValueError("Unknown or future limit notice")
    return yuan(match[2])


def collect(today):
    limits = {}
    try:
        response = download(NF, post=True)
        data = response["data"]
        if response["code"] != "ETS-5BP00000" or datetime.strptime(
            data["currentDate"], "%Y年%m月%d日"
        ).date() != today:
            raise ValueError("Response is not for today")
        for row in data["fundlist"]:
            code = row.get("fundCode")
            if code in NF_CLASSES:
                try:
                    limits[code] = nanfang(row, today)
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    print(f"::warning::Nanfang {code}: {exc}", file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"::warning::Nanfang: {exc}", file=sys.stderr)
    for code in GF_CODES:
        try:
            limits[code] = guangfa(download(GF + code), code)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            print(f"::warning::Guangfa {code}: {exc}", file=sys.stderr)
    return limits


def main():
    now = datetime.now(CN)
    limits = collect(now.date())
    missing = (set(NF_CLASSES) | set(GF_CODES)) - limits.keys()
    if missing:
        print("::warning::No verified data for " + ", ".join(sorted(missing)))
    if not limits:
        raise SystemExit("No official data. Keeping previous snapshot unchanged.")
    snapshot = {"asOf": now.isoformat(timespec="seconds"), "limits": limits}
    output = ROOT / "data" / "direct.json"
    output.parent.mkdir(exist_ok=True)
    tmp = output.with_suffix(".tmp")
    tmp.write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(output)
    print(output.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
