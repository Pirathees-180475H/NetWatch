"""Saves a report as an Excel workbook: Summary, Usage, Apps and Charts."""
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from netwatch.reports.builder import GROUPS, Report, bucket_label
from netwatch.ui import formatting

MB = "#,##0.0"
BLUE, ORANGE = "4C9EFF", "F59E42"


def _table(sheet, titles: list[str], rows: list[list], widths: list[int]) -> None:
    sheet.append(titles)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="E8EEF7")
    for row in rows:
        sheet.append(row)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"        # never treat a name as a formula
            elif isinstance(cell.value, float):
                cell.number_format = MB
    for i, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    sheet.freeze_panes = "A2"


def _chart(sheet, title: str, first: int, last: int, rows: int, stacked: bool) -> BarChart:
    chart = BarChart()
    chart.title = title
    chart.y_axis.title = "MB"
    chart.y_axis.number_format = "#,##0"
    chart.width, chart.height, chart.gapWidth = 26, 10, 40
    chart.x_axis.delete = chart.y_axis.delete = False
    chart.add_data(Reference(sheet, min_col=first, max_col=last, min_row=1, max_row=rows + 1),
                   titles_from_data=True)
    chart.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=rows + 1))
    for series, color in zip(chart.series, (BLUE, ORANGE)):
        series.graphicalProperties.solidFill = color
        series.graphicalProperties.line.solidFill = color
    if stacked:
        chart.grouping, chart.overlap = "stacked", 100
        chart.legend.position = "b"
        chart.legend.overlay = False
    else:
        chart.legend = None
    # Without this Excel draws the titles on top of the bars.
    chart.title.overlay = chart.y_axis.title.overlay = False
    chart.y_axis.majorGridlines.spPr = GraphicalProperties(ln=LineProperties(solidFill="DDE2E9"))
    return chart


def export(conn, r: Report, path: Path) -> None:
    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    busiest = f"{formatting.day(r.busiest[0])} ({formatting.size(r.busiest[1])})" if r.busiest else "–"
    projected = f"{formatting.size(r.projected)} ({r.projected_note})" if r.projected is not None \
        else r.projected_note
    for line in (["NetWatch report"], [r.title], [r.filter_text], [],
                 ["Total used", formatting.size(r.total)], ["Download", formatting.size(r.down)],
                 ["Upload", formatting.size(r.up)],
                 ["Daily average", formatting.size(r.daily_average)],
                 ["Busiest day", busiest], ["Projected for this billing cycle", projected],
                 ["By hour of day", r.hours_note],
                 ["Made on", f"{r.made:%Y-%m-%d %H:%M}"]):
        summary.append(line)
        for cell in summary[summary.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    summary["A1"].font = Font(bold=True, size=16)
    for row in range(5, summary.max_row + 1):
        summary.cell(row, 1).font = Font(bold=True)
    summary.column_dimensions["A"].width = 34
    summary.column_dimensions["B"].width = 60

    data = book.create_sheet("Usage")
    _table(data, [GROUPS[r.options.group], "Download (MB)", "Upload (MB)", "Total (MB)"],
           [[bucket_label(b.start, r.options.group, long=True), b.down / 1e6, b.up / 1e6,
             b.total / 1e6] for b in r.buckets], [20, 16, 16, 16])
    apps = book.create_sheet("Apps")
    _table(apps, ["App", "Download (MB)", "Upload (MB)", "Total (MB)"],
           [[name, down / 1e6, up / 1e6, (down + up) / 1e6] for name, down, up in r.apps],
           [44, 16, 16, 16])
    hours = book.create_sheet("Hours")
    _table(hours, ["Hour", "Total (MB)"], [[f"{h:02}:00", n / 1e6] for h, n in enumerate(r.hours)],
           [12, 16])

    charts = book.create_sheet("Charts")
    charts.add_chart(_chart(data, f"Usage per {r.options.group}", 2, 3, len(r.buckets), True), "A1")
    charts.add_chart(_chart(hours, "By hour of day", 2, 2, 24, False), "A23")
    book.save(path)
