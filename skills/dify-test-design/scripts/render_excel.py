#!/usr/bin/env python3
"""Render difycult test specification or test report JSON into a styled .xlsx workbook.

Usage:
  uv run --with openpyxl python render_excel.py spec --input spec.json --out e2e/test_spec.xlsx
  uv run --with openpyxl python render_excel.py report --input report.json --out e2e/output/run_.../report.xlsx
"""
import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Sequence

try:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
except ImportError:
    print(
        "[ERROR] openpyxl is required. Run with:\n"
        "  uv run --with openpyxl python <skill_dir>/scripts/render_excel.py ...",
        file=sys.stderr,
    )
    sys.exit(2)


FONT_FAMILY = "Calibri"
FONT_BODY = Font(name=FONT_FAMILY, size=10, color="0F172A")
FONT_BOLD = Font(name=FONT_FAMILY, size=10, bold=True, color="0F172A")
FONT_HEADER = Font(name=FONT_FAMILY, size=10, bold=True, color="FFFFFF")
FONT_SECTION = Font(name=FONT_FAMILY, size=11, bold=True, color="1E293B")
FONT_TITLE = Font(name=FONT_FAMILY, size=14, bold=True, color="0F172A")

FILL_HEADER = PatternFill(fill_type="solid", start_color="1E293B", end_color="1E293B")
FILL_SUBHEADER = PatternFill(fill_type="solid", start_color="E2E8F0", end_color="E2E8F0")
FILL_LABEL = PatternFill(fill_type="solid", start_color="F1F5F9", end_color="F1F5F9")
FILL_ZEBRA = PatternFill(fill_type="solid", start_color="F8FAFC", end_color="F8FAFC")

STATUS_STYLES = {
    "PASS": (
        PatternFill(fill_type="solid", start_color="DCFCE7", end_color="DCFCE7"),
        Font(name=FONT_FAMILY, size=10, bold=True, color="166534"),
    ),
    "SUCCEEDED": (
        PatternFill(fill_type="solid", start_color="DCFCE7", end_color="DCFCE7"),
        Font(name=FONT_FAMILY, size=10, bold=True, color="166534"),
    ),
    "FAIL": (
        PatternFill(fill_type="solid", start_color="FEE2E2", end_color="FEE2E2"),
        Font(name=FONT_FAMILY, size=10, bold=True, color="991B1B"),
    ),
    "FAILED": (
        PatternFill(fill_type="solid", start_color="FEE2E2", end_color="FEE2E2"),
        Font(name=FONT_FAMILY, size=10, bold=True, color="991B1B"),
    ),
    "PARTIAL": (
        PatternFill(fill_type="solid", start_color="FEF3C7", end_color="FEF3C7"),
        Font(name=FONT_FAMILY, size=10, bold=True, color="92400E"),
    ),
    "NOT RUN": (
        PatternFill(fill_type="solid", start_color="E2E8F0", end_color="E2E8F0"),
        Font(name=FONT_FAMILY, size=10, bold=True, color="334155"),
    ),
    "SKIPPED": (
        PatternFill(fill_type="solid", start_color="E2E8F0", end_color="E2E8F0"),
        Font(name=FONT_FAMILY, size=10, bold=True, color="334155"),
    ),
}

THIN_SIDE = Side(style="thin", color="CBD5E1")
CELL_BORDER = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)
ALIGN_TOP_LEFT = Alignment(horizontal="left", vertical="top", wrap_text=True)
ALIGN_HEADER = Alignment(horizontal="left", vertical="center", wrap_text=True)
ALIGN_STATUS = Alignment(horizontal="center", vertical="top", wrap_text=True)
ALIGN_NUM = Alignment(horizontal="right", vertical="top", wrap_text=True)


def _cell_text(val: Any) -> Any:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (list, dict)):
        return json.dumps(val, ensure_ascii=False)
    return val


def _apply_status_style(cell, raw_value: Any) -> None:
    key = str(raw_value or "").strip().upper()
    style = STATUS_STYLES.get(key)
    if style:
        fill, font = style
        cell.fill = fill
        cell.font = font
        cell.alignment = ALIGN_STATUS


def _write_table(
    ws,
    start_row: int,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    status_cols: Optional[Sequence[int]] = None,
    number_formats: Optional[Dict[int, str]] = None,
    freeze_header: bool = False,
    auto_filter: bool = False,
) -> int:
    """Write a styled table starting at `start_row` and return the next free row."""
    status_col_set = set(status_cols or ())
    num_fmt_map = number_formats or {}

    for col_idx, header in enumerate(headers, start=1):
        c = ws.cell(row=start_row, column=col_idx, value=header)
        c.font = FONT_HEADER
        c.fill = FILL_HEADER
        c.border = CELL_BORDER
        c.alignment = ALIGN_HEADER
    ws.row_dimensions[start_row].height = 24

    cur_row = start_row + 1
    for row_offset, row_values in enumerate(rows):
        for col_idx in range(1, len(headers) + 1):
            val = row_values[col_idx - 1] if col_idx - 1 < len(row_values) else ""
            c = ws.cell(row=cur_row, column=col_idx, value=_cell_text(val))
            c.font = FONT_BODY
            c.border = CELL_BORDER
            if col_idx in num_fmt_map and isinstance(val, (int, float)) and not isinstance(val, bool):
                c.number_format = num_fmt_map[col_idx]
                c.alignment = ALIGN_NUM
            elif isinstance(val, str) and val.startswith("=") and col_idx in num_fmt_map:
                c.number_format = num_fmt_map[col_idx]
                c.alignment = ALIGN_NUM
            else:
                c.alignment = ALIGN_TOP_LEFT
            if row_offset % 2 == 1:
                c.fill = FILL_ZEBRA
            if col_idx in status_col_set:
                _apply_status_style(c, val)
        cur_row += 1

    if freeze_header and start_row == 1:
        ws.freeze_panes = "A2"
    if auto_filter and len(headers) > 0:
        last_col = get_column_letter(len(headers))
        last_data_row = max(start_row, cur_row - 1)
        ws.auto_filter.ref = f"A{start_row}:{last_col}{last_data_row}"
    return cur_row


def _write_kv_section(
    ws,
    start_row: int,
    title: str,
    items: Sequence[tuple[str, Any]],
    *,
    status_keys: Optional[Sequence[str]] = None,
) -> int:
    title_cell = ws.cell(row=start_row, column=1, value=title)
    title_cell.font = FONT_SECTION
    cur = start_row + 1
    status_set = set(status_keys or ())
    for key, val in items:
        kc = ws.cell(row=cur, column=1, value=key)
        kc.font = FONT_BOLD
        kc.fill = FILL_LABEL
        kc.border = CELL_BORDER
        kc.alignment = ALIGN_TOP_LEFT

        vc = ws.cell(row=cur, column=2, value=_cell_text(val))
        vc.font = FONT_BODY
        vc.border = CELL_BORDER
        vc.alignment = ALIGN_TOP_LEFT
        if key in status_set:
            _apply_status_style(vc, val)
        cur += 1
    return cur


def _auto_fit_columns(ws, *, min_width: int = 12, max_width: int = 54) -> None:
    for col_cells in ws.columns:
        col_idx = col_cells[0].column
        longest = min_width
        for cell in col_cells:
            val = cell.value
            if val is None:
                continue
            text = str(val)
            if text.startswith("="):
                continue
            for line in text.splitlines() or [""]:
                longest = max(longest, len(line) + 3)
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(longest, min_width), max_width)


def render_spec(data: Dict[str, Any], out_path: str) -> None:
    """Build the 4-sheet test specification workbook."""
    wb = openpyxl.Workbook()
    meta = data.get("metadata") or {}

    # 1. Overview
    ws_over = wb.active
    ws_over.title = "Overview"
    ws_over.views.sheetView[0].showGridLines = True
    title_cell = ws_over.cell(row=1, column=1, value=f"Test Specification: {meta.get('workflow', '')}")
    title_cell.font = FONT_TITLE

    row = _write_kv_section(
        ws_over,
        3,
        "Metadata",
        [
            ("Workflow", meta.get("workflow", "")),
            ("DSL Version", meta.get("dsl_version", "")),
            ("Commit", meta.get("commit", "")),
            ("Updated", meta.get("updated", "")),
        ],
    )
    row += 1
    ws_over.cell(row=row, column=1, value="Branches & Error Paths").font = FONT_SECTION
    row += 1
    branch_rows = [
        [b.get("node", ""), b.get("condition", ""), b.get("target", "")]
        for b in (data.get("branches") or [])
    ]
    row = _write_table(ws_over, row, ["Node / Branch", "Condition / Strategy", "Target Path / End Node"], branch_rows)

    row += 1
    ws_over.cell(row=row, column=1, value="Assumptions & Risks").font = FONT_SECTION
    row += 1
    assumption_rows = [[i + 1, item] for i, item in enumerate(data.get("assumptions") or [])]
    _write_table(ws_over, row, ["#", "Assumption / Risk"], assumption_rows)
    _auto_fit_columns(ws_over, min_width=14, max_width=60)

    # 2. Interface
    ws_iface = wb.create_sheet("Interface")
    ws_iface.cell(row=1, column=1, value="Start Inputs").font = FONT_SECTION
    start_rows = [
        [
            v.get("variable", ""),
            v.get("type", ""),
            v.get("required", ""),
            v.get("constraints", ""),
            v.get("notes", ""),
        ]
        for v in (data.get("start_inputs") or [])
    ]
    next_r = _write_table(
        ws_iface,
        2,
        ["Variable", "Type", "Required", "Constraints / Options", "Notes"],
        start_rows,
    )
    next_r += 1
    ws_iface.cell(row=next_r, column=1, value="End Outputs").font = FONT_SECTION
    end_rows = [
        [
            o.get("end_node", ""),
            o.get("variable", ""),
            o.get("type", ""),
            o.get("source", ""),
            o.get("notes", ""),
        ]
        for o in (data.get("end_outputs") or [])
    ]
    _write_table(
        ws_iface,
        next_r + 1,
        ["End Node", "Variable", "Type", "Source", "Notes"],
        end_rows,
    )
    _auto_fit_columns(ws_iface)

    # 3. Test Cases
    ws_cases = wb.create_sheet("Test Cases")
    case_rows = [
        [
            c.get("case_id", ""),
            c.get("category", ""),
            c.get("description", ""),
            c.get("inputs", ""),
            c.get("expected_status", ""),
            c.get("expected_outputs", ""),
            c.get("expect_nodes", ""),
            c.get("expect_nodes_absent", ""),
        ]
        for c in (data.get("cases") or [])
    ]
    _write_table(
        ws_cases,
        1,
        [
            "Case ID",
            "Category",
            "Description",
            "Inputs / Fixtures",
            "Expected Status",
            "Expected Outputs",
            "Expect Nodes",
            "Expect Nodes Absent",
        ],
        case_rows,
        status_cols=(5,),
        freeze_header=True,
        auto_filter=True,
    )
    _auto_fit_columns(ws_cases)

    # 4. Fixtures
    ws_fix = wb.create_sheet("Fixtures")
    fixture_rows = [
        [fx.get("file", ""), fx.get("cases", ""), fx.get("description", "")]
        for fx in (data.get("fixtures") or [])
    ]
    _write_table(
        ws_fix,
        1,
        ["File (e2e/input/...)", "Cases", "Description"],
        fixture_rows,
        freeze_header=True,
    )
    _auto_fit_columns(ws_fix)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    wb.save(out_path)


def render_report(data: Dict[str, Any], out_path: str) -> None:
    """Build the 3-sheet test report workbook with dynamic summary formulas."""
    wb = openpyxl.Workbook()
    meta = data.get("metadata") or {}
    cases = data.get("cases") or []
    last_case_row = max(2, 1 + len(cases))

    # 1. Summary
    ws_sum = wb.active
    ws_sum.title = "Summary"
    title_cell = ws_sum.cell(row=1, column=1, value=f"Test Report: {meta.get('workflow', '')}")
    title_cell.font = FONT_TITLE

    row = _write_kv_section(
        ws_sum,
        3,
        "Execution Metadata",
        [
            ("Workflow", meta.get("workflow", "")),
            ("Commit", meta.get("commit", "")),
            ("Executed At", meta.get("executed_at", "")),
            ("API Base", meta.get("api_base", "")),
            ("Run Directory", meta.get("run_dir", "")),
            ("Verdict", meta.get("verdict", "")),
        ],
        status_keys=("Verdict",),
    )

    row += 1
    ws_sum.cell(row=row, column=1, value="Local Quality Gate (difycult check)").font = FONT_SECTION
    row += 1
    gate_rows = [
        [g.get("check", ""), g.get("result", ""), g.get("details", "")]
        for g in (data.get("quality_gate") or [])
    ]
    row = _write_table(ws_sum, row, ["Check", "Result", "Details"], gate_rows, status_cols=(2,))

    row += 1
    ws_sum.cell(row=row, column=1, value="E2E Summary").font = FONT_SECTION
    row += 1
    summary_header_row = row
    total_row = summary_header_row + 1
    passed_row = summary_header_row + 2
    summary_rows = [
        ["Total Cases", f"=COUNTA('Case Results'!A2:A{last_case_row})"],
        ["Passed", f"=COUNTIF('Case Results'!D2:D{last_case_row},\"PASS\")"],
        ["Failed", f"=COUNTIF('Case Results'!D2:D{last_case_row},\"FAIL\")"],
        ["Not Run", f"=COUNTIF('Case Results'!D2:D{last_case_row},\"NOT RUN\")"],
        ["Pass Rate", f"=IF(B{total_row}=0,0,B{passed_row}/B{total_row})"],
        ["Total Duration (s)", f"=SUM('Case Results'!E2:E{last_case_row})"],
    ]
    row = _write_table(
        ws_sum,
        summary_header_row,
        ["Metric", "Value"],
        summary_rows,
        number_formats={2: "0"},
    )
    ws_sum.cell(row=summary_header_row + 5, column=2).number_format = "0.0%"
    ws_sum.cell(row=summary_header_row + 6, column=2).number_format = "0.00"

    row += 1
    ws_sum.cell(row=row, column=1, value="Coverage Gaps & Follow-ups").font = FONT_SECTION
    row += 1
    followup_rows = [[i + 1, item] for i, item in enumerate(data.get("follow_ups") or [])]
    _write_table(ws_sum, row, ["#", "Follow-up"], followup_rows)
    _auto_fit_columns(ws_sum, min_width=16, max_width=60)

    # 2. Case Results
    ws_cases = wb.create_sheet("Case Results")
    case_rows = [
        [
            c.get("case_id", ""),
            c.get("category", ""),
            c.get("description", ""),
            c.get("result", ""),
            c.get("elapsed_sec", 0.0),
            c.get("workflow_run_id", ""),
            c.get("notes", ""),
        ]
        for c in cases
    ]
    _write_table(
        ws_cases,
        1,
        ["Case ID", "Category", "Description", "Result", "Elapsed (s)", "Workflow Run ID", "Notes"],
        case_rows,
        status_cols=(4,),
        number_formats={5: "0.00"},
        freeze_header=True,
        auto_filter=True,
    )
    _auto_fit_columns(ws_cases)

    # 3. Failures
    ws_fail = wb.create_sheet("Failures")
    fail_rows = [
        [
            f.get("case_id", ""),
            f.get("description", ""),
            f.get("failed_assertions", ""),
            f.get("first_failing_node", ""),
            f.get("root_cause", ""),
            f.get("action", ""),
        ]
        for f in (data.get("failures") or [])
    ]
    _write_table(
        ws_fail,
        1,
        ["Case ID", "Description", "Failed Assertions", "First Failing Node", "Root Cause", "Action"],
        fail_rows,
        freeze_header=True,
    )
    _auto_fit_columns(ws_fail)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    wb.save(out_path)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Render difycult test spec or report JSON into Excel (.xlsx).")
    sub = parser.add_subparsers(dest="kind", required=True)
    for kind in ("spec", "report"):
        sp = sub.add_parser(kind, help=f"Render a {kind} workbook.")
        sp.add_argument("--input", required=True, help="Path to input JSON file.")
        sp.add_argument("--out", required=True, help="Output .xlsx file path.")
    args = parser.parse_args(argv)

    with open(args.input, encoding="utf-8") as f:
        payload = json.load(f)

    if args.kind == "spec":
        render_spec(payload, args.out)
    else:
        render_report(payload, args.out)

    print(f"[render_excel] Wrote {args.kind} workbook -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
