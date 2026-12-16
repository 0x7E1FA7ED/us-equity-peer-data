# us-equity-peer-data

[中文](#中文) | [English](#english)

## 截图 / Screenshots

<table>
  <tr>
    <td width="33%"><img src="screenshots/01-home.png" alt="筛选器首页 / Screener home"></td>
    <td width="33%"><img src="screenshots/02-storage.png" alt="存储与数据存储分组 / Storage and data storage group"></td>
    <td width="33%"><img src="screenshots/03-drawer.png" alt="SNDK 公司详情与估值输入 / SNDK company details and valuation inputs"></td>
  </tr>
</table>


## 中文

这是一个 Agent Skill，用来为使用者自定的美股或在美上市股票池，准备可追溯、可复算的同行比较数据。

内容覆盖估值、增长、盈利质量和价格趋势。交付物是 UTF-8 CSV 和 README。它不做综合评分，不做投资排名，不给买卖建议，也不用于回答单只股票的即时现价。

### 仓库内容

- `SKILL.md`：Skill 说明。安装名是 us-equity-peer-data。
- `references/schema.md`：最小 CSV 表头、主键、日期、币种、单位和缺失值约定。
- `scripts/validate.py`：离线验证器。独立复算已交付的表，并写出 JSON 报告。

中文标题「美股股票池可比数据」保留在 `SKILL.md` 正文里。frontmatter 的 `name` 是英文短名 `us-equity-peer-data`，与文件夹名一致。

### 安装

把 `us-equity-peer-data` 文件夹复制到所用 agent 的 skills 目录。文件夹里必须有 `SKILL.md`。

### 使用

向 agent 提供股票池：代码、公司名和预先确定的分组。股票池是必需项。如果没有指定价格基准日或窗口，skill 会采用默认值并记录：

- 价格基准：股票池共同的最近一个已完成美股交易日。
- 财务窗口：最近 8 个已公布财季。
- 趋势窗口：最近 24 个月的月末交易日。

默认只交付公司级数据。分部、正式指引、分析师预期和筛选器界面，只在明确要求时才做。

### 验收

在 skill 文件夹中运行：

```bash
python scripts/validate.py <delivery_dir> --json <delivery_dir>/validation_report.json
```

验证器只用 Python 标准库。它检查必需文件、每项 TTM 背后的连续四个财季、累计现金流的推算、空值与已确认的零值、企业价值各项是否同一资产负债表日、市值和 ADS 比例、来源编号能否解析、分拆期间标记，以及截止日之后才披露的事实。退出码不是 0，表示这份交付还没有通过。

## English

An Agent Skill for preparing traceable, recalculable peer-comparison data for a user-defined pool of US-listed stocks.

It covers valuation, growth, profitability quality, and price trends. It delivers UTF-8 CSV files and a README. It does not produce a composite score, an investment ranking, or a buy or sell recommendation. It is also not for answering the current price of a single stock.

### What is in this repository

- `SKILL.md`: Skill instructions. The install name is us-equity-peer-data.
- `references/schema.md`: Minimum CSV headers, keys, dates, currency, units, and missing-value rules.
- `scripts/validate.py`: Offline validator. Recalculates delivered tables and writes a JSON report.

The Chinese title 美股股票池可比数据 is kept in the body of `SKILL.md`. The frontmatter `name` is the English slug `us-equity-peer-data`, which matches the folder name.

### Install

Copy the `us-equity-peer-data` folder into the skills directory used by your agent. The folder must contain `SKILL.md`.

### Use

Give the agent a stock pool: tickers, company names, and the predetermined groups. The pool is required. If the price date or windows are omitted, the skill records the defaults it adopted:

- Price basis: the latest completed US trading day shared by the pool.
- Financial window: the latest 8 published fiscal quarters.
- Trend window: month-end trading days for the latest 24 months.

Company-level data is the default deliverable. Segments, formal guidance, analyst estimates, and a screener UI are included only when requested.

### Validate

From the skill folder:

```bash
python scripts/validate.py <delivery_dir> --json <delivery_dir>/validation_report.json
```

The validator uses the Python standard library only. It checks required files, the four consecutive fiscal quarters behind each TTM metric, cumulative cash-flow derivation, blanks versus confirmed zeros, enterprise-value inputs on the same balance-sheet date, market cap and ADS ratios, resolvable source IDs, spin-period labels, and facts filed after a cutoff. A nonzero exit means the delivery has not passed.
