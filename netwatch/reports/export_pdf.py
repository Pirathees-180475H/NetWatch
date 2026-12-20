"""Saves a report as a PDF with charts, on light paper so that it prints well."""
import os
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from netwatch.reports.builder import GROUPS, Report, bucket_label, busiest_hours
from netwatch.ui import formatting

BLUE, ORANGE = colors.HexColor("#2F7FE0"), colors.HexColor("#E08A2B")
INK, GREY, LINE = (colors.HexColor(c) for c in ("#1B2129", "#5F6B7A", "#DDE2E9"))
WIDTH = A4[0] - 36 * mm
MAX_APPS = 25


def _fonts() -> tuple[str, str]:
    """Segoe UI covers far more languages than the fonts built into PDF."""
    folder = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    try:
        pdfmetrics.registerFont(TTFont("NW", str(folder / "segoeui.ttf")))
        pdfmetrics.registerFont(TTFont("NW-Bold", str(folder / "segoeuib.ttf")))
        return "NW", "NW-Bold"
    except (TTFError, OSError):
        return "Helvetica", "Helvetica-Bold"


def _bars(data: list[list[float]], labels: list[str], fills: list, font: str, height: float,
          highlight=()) -> Drawing:
    drawing = Drawing(WIDTH, height)
    chart = VerticalBarChart()
    chart.x, chart.y = 44, 20
    chart.width, chart.height = WIDTH - 50, height - 30
    chart.data = data
    chart.categoryAxis.style = "stacked"
    chart.categoryAxis.categoryNames = labels
    chart.categoryAxis.visibleTicks = False
    chart.categoryAxis.strokeColor = LINE
    chart.barSpacing, chart.groupSpacing = 0, 2 if len(labels) < 80 else 0
    top = max((sum(values) for values in zip(*data)), default=0)
    unit, name = (1e9, "GB") if top >= 2e9 else (1e6, "MB")
    chart.data = [[v / unit for v in series] for series in data]
    chart.valueAxis.valueMin = 0
    if not top:
        chart.valueAxis.valueMax = 1
    chart.valueAxis.labelTextFormat = lambda v: f"{v:g} {name}"
    chart.valueAxis.strokeColor = None
    chart.valueAxis.visibleTicks = False
    chart.valueAxis.visibleGrid, chart.valueAxis.gridStrokeColor = True, LINE
    for axis in (chart.valueAxis, chart.categoryAxis):
        axis.labels.fontName, axis.labels.fontSize = font, 7.5
        axis.labels.fillColor = GREY
    for i, fill in enumerate(fills):
        chart.bars[i].fillColor = fill
        chart.bars[i].strokeColor = None
    for i in highlight:
        chart.bars[0, i].fillColor = BLUE
        chart.bars[0, i].strokeColor = None
    drawing.add(chart)
    return drawing


def thin_labels(labels: list[str], most: int) -> list[str]:
    """Keep every 2nd, 3rd... label so that they do not overlap."""
    step = max(1, -(-len(labels) // most))
    return [text if i % step == 0 else "" for i, text in enumerate(labels)]


def export(conn, r: Report, path: Path) -> None:
    font, bold = _fonts()

    def style(size, color=INK, name=font, after=0.0):
        return ParagraphStyle("s", fontName=name, fontSize=size, leading=size * 1.35,
                              textColor=color, spaceAfter=after)

    def text(value, *args, **kw):
        return Paragraph(escape(value), style(*args, **kw))

    group = r.options.group
    cards = [("Total used", formatting.size(r.total), f"↓ {formatting.size(r.down)}   "
                                                      f"↑ {formatting.size(r.up)}"),
             ("Daily average", formatting.size(r.daily_average), ""),
             ("Busiest day", formatting.day(r.busiest[0]) if r.busiest else "–",
              formatting.size(r.busiest[1]) if r.busiest else ""),
             ("Projected for cycle", formatting.size(r.projected) if r.projected is not None
              else "–", r.projected_note)]
    row = [[text(a, 8, GREY), text(b, 15, ORANGE if r.over_cap and a.startswith("Proj") else INK,
                                   bold), text(c or " ", 8, GREY)] for a, b, c in cards]
    tiles = Table([row], colWidths=[WIDTH / 4] * 4)
    tiles.setStyle(TableStyle([("BOX", (i, 0), (i, 0), 0.6, LINE) for i in range(4)]
                              + [("VALIGN", (0, 0), (-1, -1), "TOP"),
                                 ("TOPPADDING", (0, 0), (-1, -1), 6),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))

    def table(titles, rows, widths):
        t = Table([titles] + rows, colWidths=[WIDTH * w for w in widths], repeatRows=1)
        t.setStyle(TableStyle([
            ("FONT", (0, 0), (-1, -1), font, 8.5), ("FONT", (0, 0), (-1, 0), bold, 8),
            ("TEXTCOLOR", (0, 0), (-1, 0), GREY), ("TEXTCOLOR", (0, 1), (-1, -1), INK),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
            ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)]))
        return t

    labels = thin_labels([bucket_label(b.start, group) for b in r.buckets], 16)
    peak = busiest_hours(r.hours)
    heading = dict(size=12, name=bold, after=4)
    legend = Paragraph(f'<font color="{BLUE.hexval().replace("0x", "#")}">■</font> Download   '
                       f'<font color="{ORANGE.hexval().replace("0x", "#")}">■</font> Upload',
                       style(8, GREY))
    story = [text("NetWatch report", 20, name=bold), text(r.title, 11, after=1),
             text(r.filter_text, 9, GREY, after=8), tiles, Spacer(1, 14),
             text(f"Usage per {group}", **heading), legend,
             _bars([[b.down for b in r.buckets], [b.up for b in r.buckets]], labels,
                   [BLUE, ORANGE], font, 165), Spacer(1, 10),
             text("By hour of day", **heading),
             _bars([r.hours], [f"{h:02}:00" if h % 3 == 0 else "" for h in range(24)],
                   [colors.HexColor("#A9C9F2")], font, 120,
                   [peak, (peak + 1) % 24] if peak is not None else ()),
             text(r.hours_note, 9, GREY, after=12)]

    def sizes(down, up):
        return [formatting.size(down), formatting.size(up), formatting.size(down + up)]
    columns = ["Download", "Upload", "Total"]
    if r.apps:
        more = len(r.apps) - MAX_APPS
        story += [text("Apps", **heading), table(
            ["App"] + columns, [[text(n, 8.5)] + sizes(d, u) for n, d, u in r.apps[:MAX_APPS]],
            [.49, .17, .17, .17])]
        if more > 0:
            story.append(text(f"And {more} more app{'' if more == 1 else 's'}. The CSV and Excel "
                              "files have all of them.", 8, GREY))
        story.append(Spacer(1, 14))
    used = [b for b in r.buckets if b.total]
    if used and len(used) <= 200:
        story += [text(f"Per {group}", **heading), table(
            [GROUPS[group]] + columns,
            [[bucket_label(b.start, group, long=True)] + sizes(b.down, b.up) for b in used],
            [.49, .17, .17, .17])]

    def footer(canvas, doc):
        canvas.setFont(font, 7.5)
        canvas.setFillColor(GREY)
        canvas.drawString(18 * mm, 10 * mm, f"Made by NetWatch on {formatting.day(r.made)} "
                                            f"{r.made:%Y, %H:%M}")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")

    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                      topMargin=16 * mm, bottomMargin=18 * mm, title="NetWatch report",
                      author="NetWatch").build(story, onFirstPage=footer, onLaterPages=footer)
