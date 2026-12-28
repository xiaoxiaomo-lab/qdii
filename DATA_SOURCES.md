# QDII 溢价监控的数据来源

2026-12-17 核对了[参考页面](https://ecnsfh4dp7uk.doubao.link/app/app_17m1406t1k3)交付给浏览器的脚本和主要数据接口的公开响应。以下字段名和位置按这次观察记录，可能随供应商调整。项目没有调用参考作者的服务器，也没有引入原站的微信标识、二维码、访客统计或预填直销额度。

## 参考页如何取数

| 内容 | 接口与解析方式 |
| --- | --- |
| 场内行情 | [腾讯报价示例](https://qt.gtimg.cn/q=sh513100,sz159941,s_usNDX,s_usINX)按逗号拼接证券代码，沪市加 sh、深市加 sz。返回的 JS 变量以 v_ 开头，值用波浪号拆分。下标从 0 开始。 |
| 基金报价字段 | 1 名称，3 现价，4 昨收，30 行情时间，32 涨跌幅（百分数），37 成交金额（万元），77 行情源溢价率（百分数），78 参考页采用的 IOPV。原项目将 78 当作单位净值，把 85 当作 IOPV。 |
| 指数与日线 | 腾讯简版 s_usNDX、s_usINX 的 3 为点位、5 为涨跌幅。腾讯 [美股日线](https://web.ifzq.gtimg.cn/appstock/app/usfqkline/get?param=usNDX,day,,,30,qfq)和[汇率日线](https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param=whUSDCNY,day,,,30)的 day 数组中，下标 0 是日期，2 是收盘价。 |
| 股指期货 | [新浪财经分时示例](https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_future=/GlobalFuturesService.getGlobalFuturesMinLine?symbol=NQ)返回 minLine_1d。以末条价格除以首条价格减一。该口径可能与按昨结算价计算的涨跌幅不同。 |
| 净值和申购 | 天天基金 [FundMNNBasicInformation](https://fundmobapi.eastmoney.com/FundMNewApi/FundMNNBasicInformation?FCODE=019172&deviceid=1&plat=Android&product=EFund&version=6.2.8) 的 Basic 前有两个 N。Datas 下的 DWJZ、FSRQ 是单位净值和日期，SGZT、MAXSG 是申购状态和最高申购额。暂停状态优先，即使 MAXSG 仍有数值也不能视为开放。 |
| 费用和区间涨幅 | 同一接口目录下，FundMNDetailInformation 返回 MGREXP、TRUSTEXP、SALESEXP。FundMNPeriodIncrease 的 title 和 syl 分别为周期和收益率。FundMNHisNetList 返回按日期排列的单位净值和日增长率。 |
| 市场情绪 | History of Market 的 [纳指日线](https://historyofmarket.com/api/ndx/daily.json)、[标普日线](https://historyofmarket.com/api/sp500/price.json)、[VIX](https://historyofmarket.com/api/sp500/vix.json) 和两个指数的 forward-pe.json。参考页还拼接了内置历史序列。 |
| 搜索与详情 | 参考页使用腾讯 smartbox、天天基金 fundsuggest 等搜索基金。历史溢价按同日基金交易收盘价和净值计算。 |

## 本项目的计算和差异

- IOPV 溢价率 = (现价 ÷ IOPV − 1) × 100%。没有有效的 78 时，优先使用东财披露净值，腾讯 81 作为备用，并标注“净值”。只有行情源溢价可用时单独标注“行情源”。
- 美股 ETF 的估算净值 = IOPV × (1 + 期货变动率)。纳指和纳指科技取 NQ，标普取 ES，道指取 YM，美国50 以 70% ES 和 30% NQ 近似。参考页的 ETF 分支没有额外乘汇率，不能笼统说所有品种都做了汇率修正。
- 无 IOPV 的纳指100、标普500基金 使用披露净值 × 指数变化系数 × 汇率变化系数 × 期货修正系数。汇率取[中国货币网](https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew?currency=USD%2FCNY&pageSize=30)净值日到最新公布日的美元兑人民币中间价。指数已覆盖的时段不再叠加期货。收盘后优先按纽约 16:00 附近的分时价修正，跨日只有本场数据时采用下一交易日的新浪期货参考价近似。未校正提前收市、持仓、费用和分红。
- 参考页的直销额度是手填值，部分代销限额也有静态后备值。本项目按份额分别查询天天基金代销状态及基金公司官网上限，渠道之间不互相推断。
- 本项目按需加载东财基金目录匹配中文名，再用腾讯报价验证场内代码。历史溢价用腾讯日线与东财 FundMNHisNetList 按日期匹配。十年收益缺失时按 [东财单位净值历史](https://fund.eastmoney.com/pingzhongdata/513100.js)补算，分红或拆分日使用 equityReturn，受舍入影响可能与其他平台有差异。
- 估值页的主 PE 与 Forward PE 展示取自 GitHub Pages 静态快照 `data/valuation.json`：纳指对应 [Invesco QQQ](https://www.invesco.com/us/en/financial-products/etfs/invesco-qqq-trust-series-1.html) 官方披露（含 TTM PE 与 Forward PE），标普500 的 TTM PE 对应 [Vanguard VOO](https://advisors.vanguard.com/investments/products/voo/vanguard-sp-500-etf) 官方披露、远期 12 个月 Forward PE（及 5 年 / 10 年均值）因先锋官网未披露而取自 [FactSet Earnings Insight](https://advantage.factset.com/earningsinsight) 每周报告，道琼斯对应 [State Street SPDR DIA](https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-dow-jones-industrial-average-etf-trust-dia) 官方披露（含 TTM PE 与 Forward PE FY1）。纳指与标普500 历史 PE 曲线与分位采用蛋卷基金近 10 年指数口径（`NDX`、`SP500`），道琼斯历史 PE 与分位采用 [WorldPERatio](https://worldperatio.com/index/dow-jones/) 近 10 年月频序列（DIA/道指口径）；页面展示所选区间中位数与极值，各口径分别标注且未混拼；若纳指或标普估值快照缺少历史序列，则回退读取 [History of Market](https://historyofmarket.com/) 的 `trailing` 序列（CC BY 4.0，参见[许可说明](https://historyofmarket.com/license/)），计算分位时按月均匀重采样（避免月频与日频混杂造成偏差），且样本跨度不足所选年限时不展示分位。三大指数点位日线（`ndx/daily`、`sp500/price`、`dow/price`）与 VIX 收盘历史仍来自 History of Market。
- 外部脚本在只允许脚本运行的隔离 iframe 里读取，通过 postMessage 将数据交回页面。估值 JSON 直接用 fetch。行情按北京时间工作日 09:30–11:30、13:00–15:00 约 5 秒刷新，其他时段约 60 秒。后台页面暂停。场外额度首次进入查询，点击顶部状态可重新查询。持有费率和阶段收益按自然日缓存。自选和提醒保存在浏览器本地，不跨设备同步。

公开网页接口可能限流、变更或停止服务。净值日、指数日线、期货和场内报价并非同一时点。估算值仅供参考。公开部署或商业使用前请核对各数据源的授权范围。

## 场外额度的近一年收益和跟踪表现

- **人民币比较基准**。纳指100、标普500分别取 History of Market 的美元价格指数收盘值，乘以[腾讯美元兑人民币同日收盘价](https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param=whUSDCNY,day,,,400)。两个类别共享 400 条汇率日线，独立于场内盘中估值。价格指数不含股息再投资，汇率取价时点和基准成分也可能与基金合同不同。
- **基金复权净值**。各份额请求天天基金 `FundMNHisNetList` 最近 300 条，按 `FSRQ` 排序去重。一般日期使用单位净值 `DWJZ` 的变动，分红或拆分日使用 `JZZZL` 公布的日增长率。先复权，再对齐交易日。净值已体现基金费用，不重复扣费。
- **统一日期**。每类从最近 5 个指数交易日中选择能覆盖最多完整年度份额的截止日，并列时取最新。起点为往前一年当日或之前最近有指数、汇率和相应净值的日期。各份额按同一对起止日计算，切换筛选或显示暂停不改变区间。手动刷新或北京时间跨日后重新取数。
- **近1年**。用期末复权净值除以期初复权净值再减一。场内表的区间收益仍取天天基金 `FundMNPeriodIncrease`，统计日期可能不同。
- **跟踪偏差**。近一年基金收益率减去同期人民币指数收益率，按百分点解读。例如基金涨 4.14%，指数涨 5.20%，偏差为 −1.06 个百分点。正值表示跑赢，负值表示跑输。
- **年化跟踪误差**。在上述区间中取基金、指数和汇率均有数据的相邻日期，计算基金收益率与人民币指数收益率之差。跨休市日使用相同起止日的累计变化。取全部收益差的样本标准差乘以 √242。持续固定幅度的跑输会降低累计收益，跟踪误差仍可为零。
- 缺少完整年度数据、缺少必要的复权信息或无法取得共同基准时，相关指标显示“—”。有效收益差少于 200 组时仅隐藏跟踪误差。点击基金名称可查看实际区间、样本数和基准收益。

## GitHub Pages 的直销限额

[QDII Pages 工作流](https://github.com/xiaoxiaomo-lab/qdii/actions/workflows/pages.yml)在 main 推送、手动运行和每日北京时间 08:23、13:23 触发。GitHub 的任务可能排队。脚本只查询公开产品数据，无需基金账户或自建服务。

- [南方基金产品状态及限额](https://www.nffund.com/new/transaction-guide/product-status-and-limits.html)使用空参数 POST 请求 /nfwebApi/customer/subscriptionAndRedemptionStatus。只接受当日返回、份额代码与类别一致、生效日已到的明确人民币限额或暂停状态。覆盖 016452、016453、021000。
- [广发基金个人限额](https://www.gffunds.com.cn/api/v1/funds/fund-person-limit.shtml?fundcode=021778)按代码查询，核对 CUSTTYPE 和 FUNDCODE 后读取 MAX_ALLOT_BALA。覆盖 270042、006479、021778。该字段表示个人申购上限，无法单独证明当日开放或账户余额。
- 只发布 `index.html`、`tracking.js`、`data/direct.json`、`data/valuation.json` 与 `data/factset.json`，脚本不写回仓库，线上数据以 [Pages 快照](https://xiaoxiaomo-lab.github.io/qdii/data/direct.json)为准。若某份额无法核实则留空，全部失败时中止部署。非北京时间当日快照不作为今日数据展示。点击页面刷新只重读最新已发布的直销文件。
- 本地运行 `python3 scripts/limits.py` 与 `python3 scripts/valuation.py` 更新快照，运行 `python3 -m unittest discover -s scripts` 测试解析规则，运行 `node --test scripts/test_tracking.js` 测试跟踪指标。在项目根目录使用 `python3 -m http.server 8096 --bind 127.0.0.1` 预览。直接双击 HTML 时浏览器可能禁止读取本地 JSON。

## GitHub Pages 的估值快照（QQQ / VOO / DIA 与指数 PE）

- `scripts/valuation.py` 在每次 [QDII Pages 工作流](https://github.com/xiaoxiaomo-lab/qdii/actions/workflows/pages.yml) 运行时采集并生成 `data/valuation.json`，由前端通过 `./data/valuation.json` 读取（绕开基金官网无 CORS 的限制）。
- **QQQ（Invesco 官方）**：请求 `https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/46090E103?idType=cusip&productType=ETF&variationType=fundCharacteristics&expand=nav`，校验 `cusip == "46090E103"` 后读取 `priceToEarningsRatio`、`forwardPriceToEarningsRatio`、`priceToBookRatio` 与 `effectiveDate`（月末更新）。
- **VOO（Vanguard 官方）**：优先解析 [Vanguard Advisors VOO](https://advisors.vanguard.com/investments/products/voo/vanguard-sp-500-etf) 页面内嵌的 `window.__PORTFOLIO_STATISTICS__` 与 `window.__FUNDAMENTALS_DATA__`（提取 `effectiveDate`、`peRatio`、`pbRatio`）；失败时回退解析 [Vanguard Investor VOO](https://investor.vanguard.com/investment-products/etfs/profile/voo) 中的 `priceEarningsRatio` 与 `priceEarningsRatioDate`（月末更新）。
- **标普 500 Forward PE（复用 FactSet 周报快照）**：由于 Vanguard 官网未披露 VOO Forward PE，`scripts/valuation.py` 在日常运行中直接从 `data/factset.json` 最新一期读取 S&P 500 远期 12 个月 P/E 及 5 年 / 10 年均值，不再每日重复请求 FactSet；仅当 `data/factset.json` 缺失或无有效 Forward PE 时才回退抓取 [FactSet Earnings Insight](https://advantage.factset.com/earningsinsight)。
- **FactSet 周报简报（独立每周任务 `.github/workflows/factset.yml` + `scripts/factset.py` → `data/factset.json`）**：每周六北京时间 08:05（美东周五盘后发布后）仅抓取最核心的 [FactSet Earnings Insight](https://advantage.factset.com/earningsinsight) 主周报 PDF（一次请求，不抓取博客杂讯），使用 Python 标准库 `zlib` 与 `ToUnicode` CMap 解析器（支持按页字体映射与未压缩 CMap 流）提取当期核心增速（盈利/营收/净利润率与 5 年/10 年均值、季初预期，兼容同比下滑表述）、财报季成绩单（如有）、业绩指引正负家数、远期与滚动 P/E 及高低估值板块、12 个月自下而上目标价与隐含空间、分析师买入/持有/卖出评级分布、未来季度与年度（`Q4`–`CY`）盈利营收预期、板块强弱与本周专题（`Topic of the Week`）。归档按 `reportDate` 去重倒序按年保存最多 260 期（约 5 年）；历史回填支持 `--years` 并行抓取并在节假日自动回退至周四提前版；休刊周数据未变化时跳过提交。前端 `FactSet 周报` 标签支持按年份切换查看全年周度趋势图，默认呈现最新年份与最新一期，点击图表任意周节点即可切换查看当期完整简报。
- **DIA（State Street 官方）**：抓取 [State Street SPDR DIA](https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-dow-jones-industrial-average-etf-trust-dia) 产品页 `Fund Characteristics` 与 `Index Characteristics` 表格，校验基金名称后提取 `Price/Earnings`、`Price/Earnings Ratio FY1`、`Price/Book Ratio` 与 `as of` 日期（日度更新）。
- **近 10 年历史 PE（纳指 / 标普 / 道指）**：纳指与标普请求蛋卷基金 `pe_history/NDX?day=all` 与 `pe_history/SP500?day=all`，将毫秒时间戳按北京时间（`UTC+8`）转为 `YYYY-MM-DD`、去重并升序排列（需至少 50 条有效样本）；道指解析 [WorldPERatio Dow Jones](https://worldperatio.com/index/dow-jones/) 页面内嵌月频 `detailPE_data` 序列（按页内 `calculated on` 对齐末期日期并保留近 10 年完整月频样本，需至少 60 条有效样本）。
- **容错降级**：任意单个接口失败时打印 `::warning::` 并保留仓库已有 `data/valuation.json` / `data/factset.json` 对应旧值，不会阻断主站与直销限额发布。

