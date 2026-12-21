'use strict';

// 同一天只保留一条记录。所有日期均是行情源披露的交易日，不按浏览器时区移动。
function datedRows(rows) {
  return new Map(rows.filter(([day]) => typeof day === 'string' && /^\d{4}-\d\d-\d\d$/.test(day))
    .sort(([a], [b]) => a.localeCompare(b)));
}

// 先在完整的净值序列上复权，避免跳过美股或外汇休市日发生的分红。
function adjustedNav(rows) {
  const history = datedRows(rows.map(row => [row?.FSRQ, row]));
  const nav = new Map();
  let multiplier = 1, previous = null, segment = 0;
  for (const [day, row] of history) {
    const value = Number.parseFloat(row.DWJZ);
    const event = Number.parseFloat(row.FHFCZ) > 0 ||
      /分红|派现|派发|折算|拆分|合并/.test([row.FHSP, row.FHFCBZ].join(' '));
    if (!(value > 0 && Number.isFinite(value))) {
      previous = null;
      segment++;
      continue;
    }
    if (event) {
      const growth = Number.parseFloat(row.JZZZL);
      if (previous && Number.isFinite(growth) && growth > -100) {
        multiplier *= previous * (1 + growth / 100) / value;
      } else {
        // 无法复权时只允许使用断点之后的区间。
        segment++;
        multiplier = 1;
      }
    }
    nav.set(day, { value: value * multiplier, segment });
    previous = value;
  }
  return nav;
}

function yearBefore(day) {
  const date = new Date(day);
  const month = date.getUTCMonth();
  date.setUTCFullYear(date.getUTCFullYear() - 1);
  if (date.getUTCMonth() !== month) date.setUTCDate(0); // 闰日对应上年的 2 月末
  return date.toISOString().slice(0, 10);
}

function annualError(spreads) {
  const n = spreads.length;
  if (n < 200) return null;
  const mean = spreads.reduce((sum, x) => sum + x, 0) / n;
  const variance = spreads.reduce((sum, x) => sum + (x - mean) ** 2, 0) / (n - 1);
  return Math.sqrt(242 * variance) * 100;
}

// 每个指数类别只选一次区间。histories 包括该类所有份额，不受页面筛选影响。
function compareTracking(index, rates, histories) {
  const validPrice = ([, v]) => Number.isFinite(v) && v > 0;
  const prices = datedRows(index.filter(validPrice));
  const fx = new Map(rates.filter(validPrice));
  const benchmark = new Map();
  for (const [day, price] of prices) {
    if (fx.has(day)) benchmark.set(day, price * fx.get(day));
  }
  const funds = Object.entries(histories).map(([code, rows]) => [code, adjustedNav(rows)]);
  const days = [...benchmark.keys()];
  let best = null;
  for (const end of [...prices.keys()].slice(-5).reverse()) {
    if (!benchmark.has(end)) continue;
    const cutoff = yearBefore(end);
    const available = funds.filter(([, nav]) => nav.has(end));
    // 一只份额在周年日有净值，不代表其他份额当日也估值。取能覆盖最多份额的最近共同日。
    for (let i = days.findLastIndex(day => day <= cutoff); i >= 0; i--) {
      if (available.length <= (best?.eligible.length ?? 0)) break;
      const start = days[i];
      const eligible = available.filter(([, nav]) => nav.get(start)?.segment === nav.get(end).segment);
      if (eligible.length > (best?.eligible.length ?? 0)) best = { start, end, eligible };
    }
  }
  if (!best) return null;

  const { start, end, eligible } = best;
  const period = days.filter(day => day > start && day <= end);
  const indexReturn = (benchmark.get(end) / benchmark.get(start) - 1) * 100;
  const results = {};
  for (const [code, nav] of eligible) {
    const fundReturn = (nav.get(end).value / nav.get(start).value - 1) * 100;
    const spreads = [];
    let last = start;
    for (const day of period) {
      if (!nav.has(day)) continue;
      spreads.push(nav.get(day).value / nav.get(last).value - benchmark.get(day) / benchmark.get(last));
      last = day;
    }
    results[code] = { fundReturn, difference: fundReturn - indexReturn,
      error: annualError(spreads), samples: spreads.length };
  }
  return { start, end, indexReturn, results };
}

if (typeof module !== 'undefined') module.exports = { compareTracking };
