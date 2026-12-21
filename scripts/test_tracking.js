'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { compareTracking } = require('../tracking.js');

const close = (actual, expected) => {
  assert.ok(Number.isFinite(actual) && Math.abs(actual - expected) < 1e-9,
    `expected ${expected}, got ${actual}`);
};
const row = (FSRQ, value, extra = {}) => ({ FSRQ, DWJZ: String(value), ...extra });
const fx = index => index.map(([day]) => [day, 7]);

// 整年中均匀取 n 个区间，首尾分别为 2025-01-01 和 2026-01-01。
function year(n = 242) {
  return Array.from({length: n + 1}, (_, i) => {
    const date = new Date(Date.UTC(2025, 0, 1 + Math.floor(365 * i / n)));
    return [date.toISOString().slice(0, 10), 100];
  });
}

test('人民币指数计入汇率升贬，完全复制时偏差与误差均为零', () => {
  const index = year().map(([day], i) => [day, 100 + 10 * i / 242]);
  for (const change of [0.05, -0.05]) {
    const rates = index.map(([day], i) => [day, 7 * (1 + change * i / 242)]);
    const nav = index.map(([day, price], i) => row(day, price * rates[i][1] / 700, { JZZZL: '0.01' }));
    const group = compareTracking(index, rates.reverse(), { A: nav.reverse() });
    close(group.indexReturn, (1.1 * (1 + change) - 1) * 100);
    close(group.results.A.difference, 0);
    close(group.results.A.error, 0);
    assert.equal(group.results.A.samples, 242);
  }
});

test('固定跑输产生负偏差，年化跟踪误差仍为零', () => {
  const index = year();
  const histories = {
    F: index.map(([day], i) => row(day, 0.9999 ** i)),
    I: index.map(([day], i) => row(day, 1.0001 ** i)),
  };
  const { F, I } = compareTracking(index, fx(index), histories).results;
  close(F.fundReturn, (0.9999 ** 242 - 1) * 100);
  close(F.difference, F.fundReturn);
  close(F.error, 0);
  assert.ok(I.difference > 0);
});

test('按全年配对样本计算年化样本标准差，200 组起展示，不截断至 242 组', () => {
  for (const n of [199, 200, 250]) {
    const index = year(n);
    const rows = index.map(([day], i) => row(day, i === 0 ? 1 : 1.01));
    const result = compareTracking(index, fx(index), { A: rows }).results.A;
    assert.equal(result.samples, n);
    close(result.difference, 1);
    if (n < 200) assert.equal(result.error, null);
    else close(result.error, Math.sqrt(242 / n)); // 仅一个区间有 1% 收益差
  }
});

test('按完整年度覆盖数选择共同日期，覆盖相同时优先最新，晚成立份额留空', () => {
  const index = year();
  const before = ['2024-12-30', 99];
  index.unshift(before);
  const nav = index.map(([day, price]) => row(day, price));
  const histories = { F: nav, I: nav.slice(0, -1), C: nav.slice(35), failed: [] };
  const group = compareTracking(index, fx(index), histories);
  assert.equal(group.end, '2025-12-30');
  assert.equal(group.start, '2024-12-30');
  assert.deepEqual(Object.keys(group.results), ['F', 'I']);
  close(group.results.I.difference, 0);
  const latest = compareTracking(index, fx(index), { F: nav, I: nav });
  assert.equal(latest.end, '2026-01-01');
  assert.equal(latest.start, '2025-01-01');
});

test('仅在最近五个指数交易日找截止日，起点遇休市回退到最近共同交易日', () => {
  const index = [['2024-12-30', 100], ...year()];
  const nav = index.map(([day]) => row(day, 1));
  const rates = fx(index).filter(([day]) => day !== '2025-01-01');
  assert.equal(compareTracking(index, rates, { A: nav }).start, '2024-12-30');
  assert.equal(compareTracking(index, rates, { A: nav.slice(0, -5) }), null);
  assert.equal(compareTracking(index, rates.slice(1), { A: nav.slice(2) }), null);
  assert.equal(compareTracking(index, [], { A: nav }), null);
});

test('部分份额在周年日休市时，选取能覆盖全组的最近起点', () => {
  const index = [['2024-12-30', 97], ['2024-12-31', 98], ...year()];
  const rows = index.map(([day, price]) => row(day, price));
  const other = rows.filter(r => r.FSRQ !== '2025-01-01');
  const group = compareTracking(index, fx(index), { A: rows, B: other, C: [null] });
  assert.equal(group.start, '2024-12-31');
  assert.equal(group.end, '2026-01-01');
  assert.deepEqual(Object.keys(group.results), ['A', 'B']);
  close(group.results.B.difference, 0);
});

test('跨越 2 月 29 日时用上年 2 月末，缺失日不补未来汇率', () => {
  const index = [['2023-02-28', 100], ['2023-03-01', 105], ['2024-02-29', 120]];
  const rates = [['2023-02-28', 7], ['2024-02-29', 6.5]];
  const group = compareTracking(index, rates, { A: index.map(([day, v]) => row(day, v)) });
  assert.equal(group.start, '2023-02-28');
  assert.equal(group.results.A.samples, 1);
  close(group.results.A.difference, 20 - (120 * 6.5 / 700 - 1) * 100);
});

test('休市日先做分红和拆分复权，复权所需的日增长率缺失时不跨越断点', () => {
  const index = year();
  const nav = index.map(([day], i) => row(day, i < 2 ? 1 : 0.45));
  nav.push(row('2025-01-03', 0.90, { FHSP: '每份派现金0.10元', JZZZL: '0.00' }));
  Object.assign(nav[2], { FHFCZ: '2', JZZZL: '0.00' });
  const bad = nav.map(item => item.FHSP ? {...item, JZZZL: '--'} : item);
  const result = compareTracking(index, fx(index), { A: nav, B: bad }).results;
  close(result.A.fundReturn, 0);
  close(result.A.error, 0);
  assert.equal(result.B, undefined);
});

test('基金和指数各自缺少交易日时按相邻共同日对齐，重复日期不重复计入', () => {
  const index = year().map(([day], i) => [day, 100 + i]);
  const rates = fx(index).filter((_, i) => i !== 30);
  const rows = index.map(([day, price]) => row(day, price)).filter((_, i) => i !== 40);
  const points = index.filter((_, i) => i !== 10);
  const { A } = compareTracking([...points, points[0]], rates, { A: [rows[0], ...rows] }).results;
  assert.equal(A.samples, 239);
  close(A.error, 0);
  close(A.difference, 0);
});
