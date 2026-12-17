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
- 无 IOPV 的纳指100、标普500基金按披露净值、指数日线、美元兑人民币日线和期货推算。指数基准为净值日，汇率基准为次日，均取不晚于基准日的最近日线。按纽约工作日常规时段判断美股是否开盘，开盘时不再叠加期货。未单独处理节假日、提前收市和基金实际仓位。参考页还有其他市场和持仓推算分支，本项目对缺少可靠输入的基金留空。
- 参考页的直销额度是手填值，部分代销限额也有静态后备值。本项目按份额分别查询天天基金代销状态及基金公司官网上限，渠道之间不互相推断。跟踪误差按匹配日的基金收益和美元价格指数收益之差估算，含汇率影响。
- 本项目按需加载东财基金目录匹配中文名，再用腾讯报价验证场内代码。历史溢价用腾讯日线与东财 FundMNHisNetList 按日期匹配。十年收益缺失时按 [东财单位净值历史](https://fund.eastmoney.com/pingzhongdata/513100.js)补算，分红或拆分日使用 equityReturn，受舍入影响可能与其他平台有差异。
- PE 只读取 [纳指](https://historyofmarket.com/api/ndx/forward-pe.json)和[标普](https://historyofmarket.com/api/sp500/forward-pe.json)的 trailing 序列，按可用日期计算百分位，未拼接或外推十年 PE。来源为 [History of Market](https://historyofmarket.com/)，图表和分位在本页生成，参见[许可说明](https://historyofmarket.com/license/)。
- 外部脚本在只允许脚本运行的隔离 iframe 里读取，通过 postMessage 将数据交回页面。估值 JSON 直接用 fetch。行情按北京时间工作日 09:30–11:30、13:00–15:00 约 5 秒刷新，其他时段约 60 秒。后台页面暂停。场外额度首次进入查询，点击顶部状态可重新查询。持有费率和阶段收益按自然日缓存。自选和提醒保存在浏览器本地，不跨设备同步。

公开网页接口可能限流、变更或停止服务。净值日、指数日线、期货和场内报价并非同一时点。估算值仅供参考。公开部署或商业使用前请核对各数据源的授权范围。


## GitHub Pages 的直销限额

[QDII Pages 工作流](https://github.com/xiaoxiaomo-lab/qdii/actions/workflows/pages.yml)在 main 推送、手动运行和每日北京时间 08:23、13:23 触发。GitHub 的任务可能排队。脚本只查询公开产品数据，无需基金账户或自建服务。

- [南方基金产品状态及限额](https://www.nffund.com/new/transaction-guide/product-status-and-limits.html)使用空参数 POST 请求 /nfwebApi/customer/subscriptionAndRedemptionStatus。只接受当日返回、份额代码与类别一致、生效日已到的明确人民币限额或暂停状态。覆盖 016452、016453、021000。
- [广发基金个人限额](https://www.gffunds.com.cn/api/v1/funds/fund-person-limit.shtml?fundcode=021778)按代码查询，核对 CUSTTYPE 和 FUNDCODE 后读取 MAX_ALLOT_BALA。覆盖 270042、006479、021778。该字段表示个人申购上限，无法单独证明当日开放或账户余额。
- 只发布 index.html 和 data/direct.json，脚本不写回仓库，线上数据以 [Pages 快照](https://xiaoxiaomo-lab.github.io/qdii/data/direct.json)为准。若某份额无法核实则留空，全部失败时中止部署。非北京时间当日快照不作为今日数据展示。点击页面刷新只重读最新已发布文件。
- 本地运行 python3 scripts/limits.py 更新快照，运行 python3 -m unittest discover -s scripts 测试解析规则。在项目根目录使用 python3 -m http.server 8096 --bind 127.0.0.1 预览。直接双击 HTML 时浏览器可能禁止读取本地 JSON。
