# Schema：美股股票池可比数据（最小契约）

本文件描述与已交付包（如 `batch1/revision_b`、`revision_c`）对齐的 CSV 约定。验证器 `scripts/validate.py` 按这些列名工作；若某可选列不存在则跳过依赖它的检查。

编码：UTF-8（允许 BOM）。缺失数值用空字符串，不要用 `NA`/`null` 字符串充当 0。已确认披露的零值写 `0` 或 `0.0`。

## 通用约定

| 概念 | 约定 |
|------|------|
| 主键（公司） | `ticker` |
| 主键（季度） | `ticker` + `period_end`（辅以 `fiscal_year` / `fiscal_quarter`） |
| 外键（来源） | `source_id` → `sources.csv.source_id`，或经 `legacy_source_ids` / 管道符别名映射 |
| 截止日 | README 或快照中的价格/截面 `price_asof` / 显式 `cutoff_date`；历史事实用 `filed_at` |
| 币种 | `report_currency`（财务）、`price_currency`（行情） |
| 单位 | 金额默认为原币 1 货币单位；若报表为 thousands，在 note/calibre 标明并在入库时还原 |
| 状态 | 如 `shares_status`、`short_investments_status`、`price_status` |
| 缺失原因 | 空值 + status/notes/README；禁止用 0 表示未披露 |
| 计算方法 | `披露` / `推算`（及英文别名 `as_reported` / `derived_from_cumulative`） |

## 必需文件

- `universe.csv`
- `financials_quarterly.csv`
- `prices_monthly.csv`
- `screen_snapshot.csv`
- `sources.csv`
- `README.md`

可空表（仅表头或一行说明 note）：`guidance.csv`、`estimates.csv`。按请求启用：`segments.csv`、`corporate_events.csv`、`adr_conversion.csv`、`fx_snapshot.csv`。

## universe.csv

示例表头：

```
ticker,company_name,peer_group,inclusion_basis,cik,listing_status,exchange,issuer_type,adr_or_listing_note,report_currency,fiscal_year_end_mmdd,anomaly_flags,asof_status_check
```

一行示例：

```
FTNT,Fortinet Inc,网络安全,user_provided_universe,0001261333,listed,Nasdaq,domestic,,USD,1231,,2026-12-15
```

## financials_quarterly.csv（宽表，与 revision_b/c 对齐）

一行 = 一家公司的一个财季。

核心列：

```
ticker,fiscal_year,fiscal_quarter,period_start,period_end,filed_at,form,accession_number,report_currency,source_id,
revenue,revenue_method,revenue_raw_cumulative,revenue_prior_cumulative,revenue_source_id,
gross_profit,gross_profit_method,operating_income,operating_income_method,
net_income,net_income_method,cfo,cfo_method,cfo_raw_cumulative,cfo_prior_cumulative,cfo_source_id,
capex,capex_method,capex_raw_cumulative,capex_prior_cumulative,capex_source_id,capex_positive,
sbc,sbc_method,cash,cash_asof,cash_source_id,short_investments,short_investments_asof,
short_debt,short_debt_asof,long_debt,long_debt_asof,
continuity_flag,spin_period_class,spin_effective_date,continuity_note
```

一行示例（推算 capex）：

```
FTNT,2026,Q2,2026-04-01,2026-06-30,2026-08-08,10-Q,0001261333-26-000000,USD,S2001,
2100000000,披露,,,S2001,
,,,,,,,
,,,950000000,推算,148600000,70600000,S2002,
78000000,推算,148600000,70600000,S2002,78000000,
,,,,,,,,,
,,,
```

规则：

- `method=推算` 且存在 raw/prior 累计字段时：季度值应等于 `raw_cumulative - prior_cumulative`（允许微小浮点误差）。
- 不得把累计值直接写入季度列却标成披露。
- `spin_period_class` ∈ {`分拆前`, `跨分拆`, `分拆后`, 空}。

## prices_monthly.csv

```
ticker,month_end_trading_day,close_unadjusted,close_split_only,close_total_return_adj,source_id,note
```

一行示例：

```
FTNT,2026-11-28,165.2,,170.1,S0001,close=raw; total_return=Yahoo adjclose; split_only unavailable
```

## screen_snapshot.csv

截面结果表。覆盖数必须从本表（及 universe）现算，不要抄旧报告。

关键列：

```
ticker,peer_group,price_asof,close_unadjusted,shares_outstanding,shares_outstanding_asof,shares_source_id,
market_cap,market_cap_formula,report_currency,price_currency,bs_asof,
cash,cash_asof,short_investments,short_investments_asof,short_investments_status,
short_debt,short_debt_asof,long_debt,long_debt_asof,enterprise_value,ev_formula,ev_notes,
ttm_revenue,ttm_revenue_periods,ttm_operating_income,ttm_gross_profit,ttm_cfo,ttm_capex_positive,ttm_fcf,
ttm_gross_margin,ttm_operating_margin,ttm_fcf_margin,ev_to_ttm_revenue,ev_to_ttm_operating_income,
coverage_ev_revenue,coverage_ttm_fcf_margin,coverage_growth_yoy,issuer_type,anomaly_flags,
fx_rate_used,fx_rate_date,fx_pair,fx_convention,ads_ordinary_ratio,ads_equivalent_shares
```

一行示例：

```
FTNT,网络安全,2026-12-15,171.6,734709741,2026-10-27,S2362,126076191555.6,nasdaq_close_unadjusted * shares_outstanding,USD,USD,2026-09-30,3750600000,2026-09-30,1048400000,2026-09-30,ok_same_bs_date,0,2026-09-30,497100000,2026-09-30,121774291555.6,market_cap + short_debt + long_debt - cash - short_investments,,7880900000,2025-12-31;2026-03-31;2026-06-30;2026-09-30,...
```

计算输入：

- `market_cap` ≈ `close_unadjusted * shares_outstanding`；若 ADS 比例为 `1:N` 且股数为普通股，则 `close * (ordinary / N)`。
- `enterprise_value` 仅当 cash / short_investments / short_debt / long_debt 均有值（0 允许，空不允许）且四者 `*_asof` 与 `bs_asof` 一致时填写。
- 各 `ttm_*` 由 `ttm_*_periods` 指向的四个 `period_end` 在 `financials_quarterly` 中求和；缺一则快照中对应 TTM 必须为空。

## sources.csv

去重后的来源索引。

```
source_id,source_type,url,file_id_or_accession,retrieved_on,note,legacy_source_ids
```

一行示例：

```
file_0001,price,https://query1.finance.yahoo.com/v8/finance/chart/{ticker},yahoo_v8_chart,2026-12-16,raw close archived when possible,S0001
```

解析规则：`source_id` 与 `legacy_source_ids` 均可含 `|` / `,` 分隔的别名；引用方使用其中任一 ID 即视为可解析。

## corporate_events.csv（按需）

```
ticker,event_type,event_title,effective_date,announcement_or_filing_date,status,description,source_id,locator,note
```

## adr_conversion.csv / fx_snapshot.csv（FPI 按需）

ADS 比例、普通股数、市值公式；截面汇率、方向、日期。

## 可选：facts_cutoff.csv（验收/历史截面）

用于验证「截止日后披露排除」：

```
ticker,field,value,period_end,filed_at,included_in_snapshot,source_id,note
```

若 `filed_at > cutoff_date` 且 `included_in_snapshot=yes`，验证器报错。
