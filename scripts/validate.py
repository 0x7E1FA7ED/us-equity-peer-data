#!/usr/bin/env python3
"""Offline validator for us-equity-peer-data deliveries.

Usage:
  python scripts/validate.py <delivery_dir> [--json out.json]

Recomputes what can be recomputed from CSVs. Stdlib only.
Exit code 1 if any error-level finding exists.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

REQUIRED_FILES = [
    "universe.csv",
    "financials_quarterly.csv",
    "prices_monthly.csv",
    "screen_snapshot.csv",
    "sources.csv",
    "README.md",
]

SPIN_CLASSES = {"", "分拆前", "跨分拆", "分拆后"}
DERIVED_METHODS = {"推算", "derived", "derived_from_cumulative", "derived-from-cumulative"}
DISCLOSED_METHODS = {"披露", "as_reported", "reported", "as-reported"}

TTM_FIELDS = [
    ("ttm_revenue", "revenue"),
    ("ttm_operating_income", "operating_income"),
    ("ttm_gross_profit", "gross_profit"),
    ("ttm_cfo", "cfo"),
    ("ttm_capex_positive", "capex_positive"),
    ("ttm_sbc", "sbc"),
]

EV_INPUTS = [
    ("cash", "cash_asof"),
    ("short_investments", "short_investments_asof"),
    ("short_debt", "short_debt_asof"),
    ("long_debt", "long_debt_asof"),
]


def is_blank(v: Any) -> bool:
    if v is None:
        return True
    s = str(v).strip()
    return s == "" or s.lower() in {"nan", "none", "null"}


def parse_number(v: Any) -> Optional[float]:
    if is_blank(v):
        return None
    s = str(v).strip().replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def nearly_equal(a: float, b: float, rel: float = 1e-6, abs_tol: float = 1.0) -> bool:
    return abs(a - b) <= max(abs_tol, rel * max(abs(a), abs(b), 1.0))


def expand_ids(val: Any) -> Set[str]:
    out: Set[str] = set()
    if is_blank(val):
        return out
    for part in re.split(r"[|,;]", str(val)):
        part = part.strip()
        if part:
            out.add(part)
    return out


def read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def row_key(table: str, row: Dict[str, str]) -> str:
    t = row.get("ticker", "")
    if table == "financials_quarterly":
        return f"{t}|{row.get('period_end', '')}|{row.get('fiscal_year', '')}|{row.get('fiscal_quarter', '')}"
    if table == "screen_snapshot":
        return t
    if table == "prices_monthly":
        return f"{t}|{row.get('month_end_trading_day') or row.get('date') or row.get('asof') or ''}"
    return t


def fq_sort_key(row: Dict[str, str]) -> Tuple:
    pe = row.get("period_end") or ""
    fy = parse_number(row.get("fiscal_year")) or 0
    fq = str(row.get("fiscal_quarter") or "")
    qn = 0
    m = re.search(r"(\d)", fq)
    if m:
        qn = int(m.group(1))
    return (pe, fy, qn)


def next_fiscal(fy: int, q: int) -> Tuple[int, int]:
    if q == 4:
        return fy + 1, 1
    return fy, q + 1


def extract_fy_fq(row: Dict[str, str]) -> Optional[Tuple[int, int]]:
    fy = parse_number(row.get("fiscal_year"))
    fq_raw = str(row.get("fiscal_quarter") or "")
    m = re.search(r"(\d)", fq_raw)
    if fy is None or not m:
        return None
    return int(fy), int(m.group(1))


def parse_periods(text: Any) -> List[str]:
    if is_blank(text):
        return []
    parts = re.split(r"[,;|/\s]+", str(text).strip())
    return [p for p in parts if re.match(r"^\d{4}-\d{2}-\d{2}$", p)]


def parse_ads_ratio(text: Any) -> Optional[float]:
    """Return ordinary shares per 1 ADS. 1:5 -> 5; '1 ADS = 5 Common' -> 5; 1:1 -> 1."""
    if is_blank(text):
        return None
    s = str(text)
    m = re.search(r"1\s*(?:ADS|adr)?\s*(?:=|:|to)\s*(\d+(?:\.\d+)?)", s, re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:ordinary|common|shares)", s, re.I)
    if m and "1" in s.split("=")[0] if "=" in s else True:
        # fallback 1:N
        m2 = re.search(r"1\s*:\s*(\d+(?:\.\d+)?)", s)
        if m2:
            return float(m2.group(1))
    m2 = re.search(r"1\s*:\s*(\d+(?:\.\d+)?)", s)
    if m2:
        return float(m2.group(1))
    return None


def sti_is_missing(row: Dict[str, str]) -> bool:
    if not is_blank(row.get("short_investments")):
        return False
    status = (row.get("short_investments_status") or "").lower()
    if any(k in status for k in ("missing", "blank", "no_explicit", "not_confirmed", "未", "缺")):
        return True
    # blank value with empty status still counts as missing input
    return True


class Report:
    def __init__(self, delivery_dir: Path) -> None:
        self.delivery_dir = str(delivery_dir)
        self.errors: List[Dict[str, Any]] = []
        self.warnings: List[Dict[str, Any]] = []
        self.checks: List[Dict[str, Any]] = []
        self.coverage: Dict[str, Any] = {}
        self.meta: Dict[str, Any] = {}

    def add(
        self,
        level: str,
        check: str,
        message: str,
        **kwargs: Any,
    ) -> None:
        item = {"level": level, "check": check, "message": message, **kwargs}
        self.checks.append(item)
        if level == "error":
            self.errors.append(item)
        elif level == "warning":
            self.warnings.append(item)

    def ok(self, check: str, **kwargs: Any) -> None:
        self.checks.append({"level": "ok", "check": check, "ok": True, **kwargs})

    def to_dict(self) -> Dict[str, Any]:
        return {
            "delivery_dir": self.delivery_dir,
            "n_checks": len(self.checks),
            "n_errors": len(self.errors),
            "n_warnings": len(self.warnings),
            "passed": len(self.errors) == 0,
            "coverage": self.coverage,
            "meta": self.meta,
            "errors": self.errors,
            "warnings": self.warnings,
            "checks": self.checks,
        }


def load_source_ids(sources: List[Dict[str, str]], delivery: Path) -> Set[str]:
    ids: Set[str] = set()
    for r in sources:
        ids |= expand_ids(r.get("source_id"))
        ids |= expand_ids(r.get("legacy_source_ids"))
        ids |= expand_ids(r.get("legacy_source_id"))
    # optional companion tables
    for name in ("source_locators.csv", "sources_before_dedupe.csv"):
        for r in read_csv(delivery / name):
            ids |= expand_ids(r.get("source_id"))
            ids |= expand_ids(r.get("legacy_source_ids"))
            ids |= expand_ids(r.get("legacy_source_id"))
    return ids


def collect_source_refs(
    table: str, rows: List[Dict[str, str]]
) -> List[Tuple[str, str, str, str]]:
    """Return list of (table, row_key, field, source_id)."""
    refs: List[Tuple[str, str, str, str]] = []
    if not rows:
        return refs
    fields = [c for c in rows[0].keys() if c == "source_id" or c.endswith("_source_id")]
    for r in rows:
        rk = row_key(table, r)
        for f in fields:
            for sid in expand_ids(r.get(f)):
                refs.append((table, rk, f, sid))
    return refs


def check_required_files(delivery: Path, report: Report) -> None:
    for name in REQUIRED_FILES:
        p = delivery / name
        if not p.exists():
            report.add("error", "required_files", f"missing required file: {name}", file=name)
        else:
            report.ok("required_files", file=name)


def check_ttm_and_quarters(
    financials: List[Dict[str, str]],
    snapshot: List[Dict[str, str]],
    report: Report,
) -> None:
    by_ticker: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for r in financials:
        if r.get("ticker"):
            by_ticker[r["ticker"]].append(r)
    for t, rows in by_ticker.items():
        rows.sort(key=fq_sort_key)

    snap_by = {r["ticker"]: r for r in snapshot if r.get("ticker")}

    for ticker, srow in snap_by.items():
        rows = by_ticker.get(ticker, [])
        by_pe = {r.get("period_end"): r for r in rows if r.get("period_end")}
        periods = parse_periods(srow.get("ttm_revenue_periods"))
        if not periods:
            # If any TTM metric present, periods should be listed
            if any(not is_blank(srow.get(m)) for m, _ in TTM_FIELDS):
                report.add(
                    "warning",
                    "ttm_periods_missing",
                    "TTM values present but ttm_revenue_periods empty",
                    ticker=ticker,
                    table="screen_snapshot",
                    row=ticker,
                    field="ttm_revenue_periods",
                )
            continue

        # consecutive fiscal quarters when fy/fq available
        fq_pairs = []
        for pe in periods:
            r = by_pe.get(pe)
            if not r:
                continue
            pair = extract_fy_fq(r)
            if pair:
                fq_pairs.append(pair)
        if len(fq_pairs) == 4:
            ok_seq = True
            for i in range(3):
                if next_fiscal(*fq_pairs[i]) != fq_pairs[i + 1]:
                    ok_seq = False
                    break
            if ok_seq:
                report.ok("ttm_four_consecutive", ticker=ticker, periods=periods)
            else:
                report.add(
                    "error",
                    "ttm_four_consecutive",
                    f"TTM periods not four consecutive fiscal quarters: {fq_pairs}",
                    ticker=ticker,
                    periods=periods,
                )
        elif len(periods) == 4:
            # fall back: period_end chronological uniqueness
            if periods == sorted(periods) and len(set(periods)) == 4:
                report.ok("ttm_four_periods_sorted", ticker=ticker, periods=periods)
            else:
                report.add(
                    "warning",
                    "ttm_four_periods",
                    "Could not verify fiscal consecutive; period list irregular",
                    ticker=ticker,
                    periods=periods,
                )

        for snap_field, q_field in TTM_FIELDS:
            snap_val = parse_number(srow.get(snap_field))
            values = []
            missing = []
            for pe in periods:
                r = by_pe.get(pe)
                if not r:
                    missing.append(pe)
                    values.append(None)
                    continue
                # capex_positive may be derived from capex
                raw = r.get(q_field)
                if q_field == "capex_positive" and is_blank(raw):
                    capex = parse_number(r.get("capex"))
                    raw = abs(capex) if capex is not None else None
                    val = raw if isinstance(raw, float) else None
                else:
                    val = parse_number(raw)
                if val is None:
                    missing.append(pe)
                values.append(val)

            if missing:
                if snap_val is not None:
                    report.add(
                        "error",
                        "ttm_blank_if_missing_quarter",
                        f"{snap_field} should be blank; missing quarters: {missing}",
                        ticker=ticker,
                        table="screen_snapshot",
                        row=ticker,
                        field=snap_field,
                        missing_periods=missing,
                    )
                else:
                    report.ok(
                        "ttm_blank_if_missing_quarter",
                        ticker=ticker,
                        field=snap_field,
                        missing_periods=missing,
                    )
                continue

            recomputed = sum(v for v in values if v is not None)
            if snap_val is None:
                report.add(
                    "error",
                    "ttm_recompute",
                    f"{snap_field} blank but four inputs present; expected {recomputed}",
                    ticker=ticker,
                    field=snap_field,
                )
            elif not nearly_equal(snap_val, recomputed, abs_tol=5.0):
                report.add(
                    "error",
                    "ttm_recompute",
                    f"{snap_field}={snap_val} != recomputed {recomputed}",
                    ticker=ticker,
                    field=snap_field,
                    expected=recomputed,
                    actual=snap_val,
                )
            else:
                report.ok("ttm_recompute", ticker=ticker, field=snap_field)

        # FCF = CFO - Capex
        cfo = parse_number(srow.get("ttm_cfo"))
        capex = parse_number(srow.get("ttm_capex_positive"))
        fcf = parse_number(srow.get("ttm_fcf"))
        if cfo is None or capex is None:
            if fcf is not None:
                report.add(
                    "error",
                    "ttm_fcf",
                    "ttm_fcf present but cfo/capex incomplete",
                    ticker=ticker,
                    field="ttm_fcf",
                )
            else:
                report.ok("ttm_fcf_blank_when_inputs_missing", ticker=ticker)
        else:
            expected = cfo - capex
            if fcf is None or not nearly_equal(fcf, expected, abs_tol=5.0):
                report.add(
                    "error",
                    "ttm_fcf",
                    f"ttm_fcf expected {expected}, got {fcf}",
                    ticker=ticker,
                    field="ttm_fcf",
                )
            else:
                report.ok("ttm_fcf", ticker=ticker)


def check_derived_cumulative(financials: List[Dict[str, str]], report: Report) -> None:
    metrics = ["revenue", "cfo", "capex", "gross_profit", "operating_income", "net_income", "sbc"]
    for r in financials:
        ticker = r.get("ticker", "")
        pe = r.get("period_end", "")
        rk = row_key("financials_quarterly", r)
        for m in metrics:
            method = (r.get(f"{m}_method") or r.get("method") or "").strip()
            if method not in DERIVED_METHODS:
                continue
            raw = parse_number(r.get(f"{m}_raw_cumulative"))
            prior = parse_number(r.get(f"{m}_prior_cumulative"))
            val = parse_number(r.get(m))
            if raw is None or prior is None:
                report.add(
                    "warning",
                    "derived_missing_cumulative_inputs",
                    f"{m} marked derived but raw/prior cumulative missing",
                    ticker=ticker,
                    table="financials_quarterly",
                    row=rk,
                    field=m,
                    period_end=pe,
                )
                continue
            expected = raw - prior
            # Guard: derived quarter must not equal the cumulative itself when prior exists
            if val is not None and nearly_equal(val, raw) and not nearly_equal(prior, 0.0):
                report.add(
                    "error",
                    "derived_copied_cumulative",
                    f"{m} looks like cumulative copied into quarter (val==raw_cumulative)",
                    ticker=ticker,
                    table="financials_quarterly",
                    row=rk,
                    field=m,
                    period_end=pe,
                )
                continue
            if val is None or not nearly_equal(val, expected, abs_tol=5.0):
                report.add(
                    "error",
                    "derived_cumulative_diff",
                    f"{m} derived expected {expected} (raw-prior), got {val}",
                    ticker=ticker,
                    table="financials_quarterly",
                    row=rk,
                    field=m,
                    period_end=pe,
                    expected=expected,
                    actual=val,
                )
            else:
                report.ok("derived_cumulative_diff", ticker=ticker, field=m, period_end=pe)


def check_blank_vs_zero_and_ev(snapshot: List[Dict[str, str]], report: Report) -> None:
    for r in snapshot:
        ticker = r.get("ticker", "")
        rk = ticker
        bs_asof = (r.get("bs_asof") or "").strip()
        missing_inputs = []
        asof_mismatch = []
        present_vals = {}
        for field, asof_field in EV_INPUTS:
            val = r.get(field)
            asof = (r.get(asof_field) or "").strip()
            if field == "short_investments" and sti_is_missing(r):
                missing_inputs.append(field)
                continue
            if is_blank(val):
                missing_inputs.append(field)
                continue
            num = parse_number(val)
            if num is None:
                missing_inputs.append(field)
                continue
            present_vals[field] = num
            if bs_asof and asof and asof != bs_asof:
                asof_mismatch.append((field, asof))
            elif bs_asof and not asof:
                asof_mismatch.append((field, ""))

        ev = parse_number(r.get("enterprise_value"))
        mcap = parse_number(r.get("market_cap"))

        if asof_mismatch:
            report.add(
                "error",
                "ev_bs_asof_alignment",
                f"EV balance-sheet inputs not on bs_asof={bs_asof}: {asof_mismatch}",
                ticker=ticker,
                table="screen_snapshot",
                row=rk,
                field="bs_asof",
            )
        elif not missing_inputs and bs_asof:
            report.ok("ev_bs_asof_alignment", ticker=ticker, bs_asof=bs_asof)

        if missing_inputs:
            if ev is not None:
                report.add(
                    "error",
                    "ev_blank_if_missing_input",
                    f"enterprise_value present but missing inputs: {missing_inputs}",
                    ticker=ticker,
                    table="screen_snapshot",
                    row=rk,
                    field="enterprise_value",
                    missing_inputs=missing_inputs,
                )
            else:
                report.ok(
                    "ev_blank_if_missing_input",
                    ticker=ticker,
                    missing_inputs=missing_inputs,
                )
        else:
            # confirmed zeros allowed
            if any(present_vals.get(f) == 0.0 for f in ("short_debt", "long_debt", "short_investments", "cash")):
                report.ok("ev_zero_input_allowed", ticker=ticker, values=present_vals)
            report_ccy = (r.get("report_currency") or "").strip().upper()
            price_ccy = (r.get("price_currency") or "").strip().upper()
            has_fx = not is_blank(r.get("fx_rate_used")) or (
                not is_blank(r.get("cash_fx_usd"))
                and not is_blank(r.get("short_debt_fx_usd"))
                and not is_blank(r.get("long_debt_fx_usd"))
            )
            notes = (r.get("ev_notes") or "") + " " + (r.get("ev_fx_note") or "")
            currency_blocked = (
                report_ccy
                and price_ccy
                and report_ccy != price_ccy
                and not has_fx
            ) or ("currency_mismatch" in notes.lower() and not has_fx)
            if currency_blocked:
                if ev is not None:
                    report.add(
                        "error",
                        "ev_currency_mismatch",
                        "EV filled despite currency mismatch without FX conversion",
                        ticker=ticker,
                        field="enterprise_value",
                    )
                else:
                    report.ok(
                        "ev_blank_currency_mismatch",
                        ticker=ticker,
                        report_currency=report_ccy,
                        price_currency=price_ccy,
                    )
            elif mcap is None:
                report.add(
                    "error",
                    "ev_recompute",
                    "EV inputs complete but market_cap missing",
                    ticker=ticker,
                    field="enterprise_value",
                )
            else:
                expected = (
                    mcap
                    + present_vals["short_debt"]
                    + present_vals["long_debt"]
                    - present_vals["cash"]
                    - present_vals["short_investments"]
                )
                # FX: if fx converted USD components exist, prefer them when report currency != price
                if (
                    not is_blank(r.get("cash_fx_usd"))
                    and not is_blank(r.get("short_debt_fx_usd"))
                    and not is_blank(r.get("long_debt_fx_usd"))
                ):
                    sti_fx = parse_number(r.get("short_investments_fx_usd"))
                    if sti_fx is None and not is_blank(r.get("short_investments")):
                        # may still be USD-native STI; leave local formula
                        pass
                    elif sti_fx is not None or parse_number(r.get("short_investments")) == 0:
                        expected = (
                            mcap
                            + float(r["short_debt_fx_usd"])
                            + float(r["long_debt_fx_usd"])
                            - float(r["cash_fx_usd"])
                            - (sti_fx or 0.0)
                        )
                        if is_blank(r.get("fx_convention")) and is_blank(r.get("fx_pair")):
                            report.add(
                                "warning",
                                "fx_direction_missing",
                                "FX-converted EV components present but fx_pair/convention missing",
                                ticker=ticker,
                            )
                if ev is None or not nearly_equal(ev, expected, abs_tol=50.0):
                    report.add(
                        "error",
                        "ev_recompute",
                        f"enterprise_value expected {expected}, got {ev}",
                        ticker=ticker,
                        table="screen_snapshot",
                        row=rk,
                        field="enterprise_value",
                        expected=expected,
                        actual=ev,
                    )
                else:
                    report.ok("ev_recompute", ticker=ticker)


def check_market_cap_and_ads(snapshot: List[Dict[str, str]], report: Report) -> None:
    for r in snapshot:
        ticker = r.get("ticker", "")
        price = parse_number(r.get("close_unadjusted"))
        shares = parse_number(r.get("shares_outstanding"))
        mcap = parse_number(r.get("market_cap"))
        if price is None or shares is None:
            if mcap is not None:
                report.add(
                    "warning",
                    "market_cap_inputs",
                    "market_cap present but price or shares missing",
                    ticker=ticker,
                    field="market_cap",
                )
            continue
        ratio = parse_ads_ratio(r.get("ads_ordinary_ratio"))
        formula = (r.get("market_cap_formula") or "").lower()
        if ratio and ratio != 1.0 and (
            "ads" in formula or "/ 5" in formula or f"/ {int(ratio)}" in formula or "ordinary" in formula
        ):
            expected = price * (shares / ratio)
        elif ratio and ratio != 1.0 and not is_blank(r.get("ads_equivalent_shares")):
            ads_eq = parse_number(r.get("ads_equivalent_shares"))
            expected = price * ads_eq if ads_eq is not None else price * (shares / ratio)
        else:
            expected = price * shares
        issuer = (r.get("issuer_type") or "").lower()
        needs_ads = bool(ratio) or "ads" in (r.get("market_cap_note") or "").lower() or issuer in {"fpi", "foreign"}
        if mcap is None:
            if needs_ads and ratio is None:
                report.add(
                    "warning",
                    "market_cap_blank_pending_ads",
                    "market_cap blank pending ADS/ordinary ratio; not forcing price*shares",
                    ticker=ticker,
                    field="market_cap",
                )
            elif "adr" in (r.get("market_cap_note") or "").lower() or "ads" in (r.get("anomaly_flags") or "").lower():
                report.add(
                    "warning",
                    "market_cap_blank_pending_ads",
                    "market_cap blank with ADR/ADS anomaly note",
                    ticker=ticker,
                    field="market_cap",
                )
            else:
                report.add(
                    "error",
                    "market_cap_recompute",
                    f"market_cap blank; expected ~ {expected}",
                    ticker=ticker,
                    field="market_cap",
                )
        elif not nearly_equal(mcap, expected, abs_tol=100.0):
            # try inverted interpretation: shares already ADS-equivalent
            alt = price * shares
            if ratio and nearly_equal(mcap, alt, abs_tol=100.0):
                report.ok("market_cap_recompute", ticker=ticker, note="shares already trading units")
            else:
                report.add(
                    "error",
                    "market_cap_recompute",
                    f"market_cap={mcap} != expected {expected} (ratio={ratio})",
                    ticker=ticker,
                    table="screen_snapshot",
                    row=ticker,
                    field="market_cap",
                    expected=expected,
                    actual=mcap,
                    ads_ordinary_ratio=r.get("ads_ordinary_ratio"),
                )
        else:
            report.ok("market_cap_recompute", ticker=ticker, ads_ratio=ratio)


def check_split_basis(prices: List[Dict[str, str]], snapshot: List[Dict[str, str]], report: Report) -> None:
    # If both unadjusted and split-only exist, valuation price must be unadjusted.
    for r in snapshot:
        ticker = r.get("ticker", "")
        method = (r.get("price_method") or "") + " " + (r.get("market_cap_formula") or "")
        if "adj" in method.lower() and "unadjusted" not in method.lower():
            report.add(
                "error",
                "split_basis",
                "valuation price method looks adjusted; need unadjusted close for market cap",
                ticker=ticker,
                field="price_method",
            )
        else:
            if not is_blank(r.get("close_unadjusted")):
                report.ok("split_basis_snapshot_unadjusted", ticker=ticker)

    if prices and "close_unadjusted" in prices[0] and (
        "close_split_only" in prices[0] or "close_total_return_adj" in prices[0]
    ):
        report.ok("split_basis_price_columns_present", n=len(prices))
        # ensure split-only not silently equal to total-return for all rows when both present
        both = [
            r
            for r in prices
            if not is_blank(r.get("close_split_only")) and not is_blank(r.get("close_total_return_adj"))
        ]
        if both:
            same = sum(
                1
                for r in both
                if nearly_equal(float(r["close_split_only"]), float(r["close_total_return_adj"]))
            )
            if same == len(both):
                report.add(
                    "warning",
                    "split_basis_columns_identical",
                    "close_split_only equals close_total_return_adj on all rows; verify split-only series",
                )


def check_sources(
    source_ids: Set[str],
    refs: List[Tuple[str, str, str, str]],
    report: Report,
) -> None:
    dangling = []
    for table, rk, field, sid in refs:
        if sid not in source_ids:
            dangling.append((table, rk, field, sid))
            report.add(
                "error",
                "source_id_resolve",
                f"dangling source_id {sid}",
                table=table,
                row=rk,
                field=field,
                source_id=sid,
            )
    if not dangling:
        report.ok("source_id_resolve", n_refs=len(refs), n_sources=len(source_ids))
    else:
        report.meta["n_dangling_sources"] = len(dangling)


def check_spin(financials: List[Dict[str, str]], report: Report) -> None:
    if not financials or "spin_period_class" not in financials[0]:
        return
    for r in financials:
        cls = (r.get("spin_period_class") or "").strip()
        if cls not in SPIN_CLASSES:
            report.add(
                "error",
                "spin_period_class",
                f"invalid spin_period_class={cls!r}",
                ticker=r.get("ticker"),
                table="financials_quarterly",
                row=row_key("financials_quarterly", r),
                field="spin_period_class",
            )
        else:
            if cls:
                note = r.get("continuity_note") or r.get("continuity_flag") or ""
                if cls in {"分拆前", "跨分拆"} and not note:
                    report.add(
                        "warning",
                        "spin_comparison_scope",
                        "pre/cross-spin quarter lacks continuity note",
                        ticker=r.get("ticker"),
                        period_end=r.get("period_end"),
                        spin_period_class=cls,
                    )
    report.ok("spin_period_class_values_checked")


def check_cutoff(delivery: Path, report: Report) -> None:
    cutoff = None
    readme = delivery / "README.md"
    if readme.exists():
        text = readme.read_text(encoding="utf-8")
        m = re.search(r"cutoff[_ ]date\s*[:=]\s*(\d{4}-\d{2}-\d{2})", text, re.I)
        if m:
            cutoff = m.group(1)
        if not cutoff:
            m = re.search(r"截面截止[^\d]*(\d{4}-\d{2}-\d{2})", text)
            if m:
                cutoff = m.group(1)
    meta_path = delivery / "cutoff.json"
    if meta_path.exists():
        try:
            cutoff = json.loads(meta_path.read_text(encoding="utf-8")).get("cutoff_date", cutoff)
        except json.JSONDecodeError:
            report.add("warning", "cutoff_json", "cutoff.json not valid JSON")

    facts = read_csv(delivery / "facts_cutoff.csv")
    if not facts:
        if cutoff:
            report.meta["cutoff_date"] = cutoff
        return
    if not cutoff:
        # allow per-row cutoff
        pass
    for r in facts:
        filed = (r.get("filed_at") or "").strip()
        row_cutoff = (r.get("cutoff_date") or cutoff or "").strip()
        included = (r.get("included_in_snapshot") or "").strip().lower()
        if not filed or not row_cutoff:
            continue
        if filed > row_cutoff and included in {"yes", "true", "1", "y"}:
            report.add(
                "error",
                "cutoff_exclusion",
                f"fact filed_at={filed} after cutoff={row_cutoff} but included_in_snapshot={included}",
                ticker=r.get("ticker"),
                table="facts_cutoff.csv",
                row=f"{r.get('ticker')}|{r.get('field')}|{r.get('period_end')}",
                field="included_in_snapshot",
            )
        elif filed > row_cutoff and included in {"no", "false", "0", "n", ""}:
            report.ok(
                "cutoff_exclusion",
                ticker=r.get("ticker"),
                filed_at=filed,
                cutoff=row_cutoff,
            )
    report.meta["cutoff_date"] = cutoff


def coverage_from_snapshot(universe: List[Dict[str, str]], snapshot: List[Dict[str, str]]) -> Dict[str, Any]:
    n = len([r for r in universe if r.get("ticker")])
    snap = [r for r in snapshot if r.get("ticker")]
    def count(pred):
        return sum(1 for r in snap if pred(r))

    cov = {
        "n_universe": n,
        "n_snapshot": len(snap),
        "n_with_market_cap": count(lambda r: parse_number(r.get("market_cap")) is not None),
        "n_with_ev": count(lambda r: parse_number(r.get("enterprise_value")) is not None),
        "n_with_ttm_revenue": count(lambda r: parse_number(r.get("ttm_revenue")) is not None),
        "n_with_ttm_fcf": count(lambda r: parse_number(r.get("ttm_fcf")) is not None),
        "n_coverage_ev_revenue_yes": count(
            lambda r: (r.get("coverage_ev_revenue") or "").strip().lower() in {"yes", "y", "true"}
        ),
        "n_coverage_ttm_fcf_margin_yes": count(
            lambda r: (r.get("coverage_ttm_fcf_margin") or "").strip().lower() in {"yes", "y", "true"}
        ),
    }
    return cov


def validate_delivery(delivery: Path) -> Report:
    report = Report(delivery)
    check_required_files(delivery, report)

    universe = read_csv(delivery / "universe.csv")
    financials = read_csv(delivery / "financials_quarterly.csv")
    prices = read_csv(delivery / "prices_monthly.csv")
    snapshot = read_csv(delivery / "screen_snapshot.csv")
    sources = read_csv(delivery / "sources.csv")

    report.meta["n_universe_rows"] = len(universe)
    report.meta["n_financial_rows"] = len(financials)
    report.meta["n_snapshot_rows"] = len(snapshot)
    report.meta["n_source_rows"] = len(sources)

    if financials and snapshot:
        check_ttm_and_quarters(financials, snapshot, report)
        check_derived_cumulative(financials, report)
        check_spin(financials, report)
    if snapshot:
        check_blank_vs_zero_and_ev(snapshot, report)
        check_market_cap_and_ads(snapshot, report)
    if prices or snapshot:
        check_split_basis(prices, snapshot, report)

    source_ids = load_source_ids(sources, delivery)
    refs: List[Tuple[str, str, str, str]] = []
    refs += collect_source_refs("financials_quarterly", financials)
    refs += collect_source_refs("screen_snapshot", snapshot)
    refs += collect_source_refs("prices_monthly", prices)
    for extra in ("corporate_events.csv", "guidance.csv", "adr_conversion.csv", "balance_sheet_supplement.csv", "company_quarterly_supplement.csv", "snapshot_facts.csv"):
        erows = read_csv(delivery / extra)
        if erows:
            refs += collect_source_refs(extra.replace(".csv", ""), erows)
    check_sources(source_ids, refs, report)
    check_cutoff(delivery, report)

    report.coverage = coverage_from_snapshot(universe, snapshot)
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Validate us-equity-peer-data delivery")
    parser.add_argument("delivery_dir", type=Path)
    parser.add_argument("--json", dest="json_out", type=Path, default=None)
    args = parser.parse_args(argv)

    delivery = args.delivery_dir.resolve()
    if not delivery.is_dir():
        print(f"ERROR: not a directory: {delivery}", file=sys.stderr)
        return 2

    report = validate_delivery(delivery)
    payload = report.to_dict()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text + "\n", encoding="utf-8")
    print(
        f"validate {delivery}: passed={payload['passed']} errors={payload['n_errors']} "
        f"warnings={payload['n_warnings']} coverage={payload['coverage']}"
    )
    if payload["errors"]:
        for e in payload["errors"][:30]:
            loc = f"{e.get('table','')}.{e.get('field','')} row={e.get('row','')}"
            print(f"  ERROR [{e.get('check')}] {e.get('message')} ({loc})")
        if len(payload["errors"]) > 30:
            print(f"  ... {len(payload['errors']) - 30} more errors")
    return 0 if payload["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
