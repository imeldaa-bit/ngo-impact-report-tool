"""
NGO Impact Report Tool

Reads field data (e.g. patients treated, locations, dates, program names)
from an uploaded CSV or Excel file, summarizes it, generates a donor-ready
narrative with an LLM via OpenRouter, and compiles everything into a
polished PDF impact report.
"""

import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from dotenv import load_dotenv
from openai import OpenAI
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_MODEL_NAME = "google/gemini-2.5-flash"

ACCENT_COLOR = colors.HexColor("#1f6f4a")
ACCENT_LIGHT = colors.HexColor("#eaf3ee")
MUTED_COLOR = colors.HexColor("#6b7785")
BORDER_COLOR = colors.HexColor("#d7dee5")


class ImpactReportError(Exception):
    """Raised when the impact report cannot be generated."""


def safe_filename(name):
    """Turn a name into a filesystem-safe base filename (without extension)."""
    safe = "".join(c if c.isalnum() or c in " _-" else "" for c in name).strip()
    safe = safe.replace(" ", "_") or "ngo_impact_report"
    return safe


def load_data(file_path):
    """Load a CSV or Excel file into a DataFrame."""
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext == ".csv":
            df = pd.read_csv(file_path)
        elif ext in (".xlsx", ".xls"):
            df = pd.read_excel(file_path)
        else:
            raise ImpactReportError(
                "Unsupported file type. Please upload a .csv, .xlsx, or .xls file."
            )
    except ImpactReportError:
        raise
    except Exception as exc:
        raise ImpactReportError(f"Could not read the uploaded file: {exc}")

    df.columns = [str(c).strip() for c in df.columns]
    df = df.dropna(how="all")

    if df.empty:
        raise ImpactReportError("The uploaded file contains no data.")

    return df


def classify_columns(df):
    """Split columns into numeric, date, and categorical groups."""
    numeric_cols = []
    date_cols = []
    categorical_cols = []

    for col in df.columns:
        series = df[col]

        if pd.api.types.is_numeric_dtype(series):
            numeric_cols.append(col)
            continue

        if pd.api.types.is_datetime64_any_dtype(series):
            date_cols.append(col)
            continue

        parsed = pd.to_datetime(series, errors="coerce", format="mixed")
        if parsed.notna().mean() > 0.8:
            date_cols.append(col)
            continue

        categorical_cols.append(col)

    return numeric_cols, date_cols, categorical_cols


def summarize_data(df):
    """Compute totals, date range, and category breakdowns from the data."""
    numeric_cols, date_cols, categorical_cols = classify_columns(df)

    summary = {
        "row_count": len(df),
        "numeric_totals": {},
        "breakdowns": [],
        "date_range": None,
        "primary_date_col": None,
    }

    for col in numeric_cols:
        series = df[col].dropna()
        if series.empty:
            continue
        summary["numeric_totals"][col] = {
            "sum": float(series.sum()),
            "average": float(series.mean()),
            "min": float(series.min()),
            "max": float(series.max()),
        }

    # Use the top 2 numeric columns (by total) for category breakdowns, so
    # the report covers each major metric rather than just the largest one.
    top_numeric_cols = sorted(
        summary["numeric_totals"], key=lambda c: summary["numeric_totals"][c]["sum"], reverse=True
    )[:2]

    for col in categorical_cols[:3]:
        nunique = df[col].nunique(dropna=True)
        if not (1 < nunique <= 25):
            continue

        if top_numeric_cols:
            for num_col in top_numeric_cols:
                grouped = df.groupby(col)[num_col].sum().sort_values(ascending=False)
                summary["breakdowns"].append({
                    "column": col,
                    "metric": num_col,
                    "data": grouped.to_dict(),
                })
        else:
            grouped = df[col].value_counts()
            summary["breakdowns"].append({
                "column": col,
                "metric": "Number of records",
                "data": grouped.to_dict(),
            })

    if date_cols:
        col = date_cols[0]
        parsed = pd.to_datetime(df[col], errors="coerce", format="mixed")
        valid = parsed.dropna()
        if not valid.empty:
            summary["date_range"] = (valid.min(), valid.max())
            summary["primary_date_col"] = col

    return summary


def build_data_summary_text(summary):
    """Turn the summary dict into plain text for the LLM prompt."""
    lines = [f"Total records in dataset: {summary['row_count']:,}"]

    if summary.get("date_range"):
        start, end = summary["date_range"]
        lines.append(
            f"Reporting period (from '{summary['primary_date_col']}'): "
            f"{start.date()} to {end.date()}"
        )

    if summary["numeric_totals"]:
        lines.append("\nKey numeric metrics:")
        for col, stats in summary["numeric_totals"].items():
            lines.append(
                f"- {col}: total = {stats['sum']:,.0f}, "
                f"average per record = {stats['average']:,.1f}"
            )

    for breakdown in summary["breakdowns"]:
        lines.append(f"\nBreakdown of '{breakdown['metric']}' by {breakdown['column']}:")
        for key, value in sorted(breakdown["data"].items(), key=lambda kv: kv[1], reverse=True):
            lines.append(f"- {key}: {value:,.0f}")

    return "\n".join(lines)


def build_charts(summary, chart_dir):
    """Render a horizontal bar chart for each category breakdown."""
    charts = []
    for breakdown in summary["breakdowns"][:6]:
        data = breakdown["data"]
        if not data:
            continue

        items = sorted(data.items(), key=lambda kv: kv[1], reverse=True)[:10]
        labels = [str(k) for k, _ in items]
        values = [v for _, v in items]

        fig_width = 6.5
        fig_height = max(2.2, 0.35 * len(labels) + 1.2)

        fig, ax = plt.subplots(figsize=(fig_width, fig_height))
        ax.barh(labels, values, color="#2e8b57")
        ax.invert_yaxis()
        ax.set_xlabel(breakdown["metric"])
        ax.set_title(f"{breakdown['metric']} by {breakdown['column']}")
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        fig.tight_layout()

        path = os.path.join(chart_dir, f"chart_{len(charts)}.png")
        fig.savefig(path, dpi=150)
        plt.close(fig)

        charts.append({
            "title": f"{breakdown['metric']} by {breakdown['column']}",
            "path": path,
            "width": fig_width,
            "height": fig_height,
        })

    return charts


def configure_openrouter():
    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise ImpactReportError(
            "OPENROUTER_API_KEY not found. Set it in a .env file or as an "
            "environment variable before running this script."
        )
    return OpenAI(api_key=api_key, base_url=OPENROUTER_BASE_URL)


def llm_generate(client, prompt, max_tokens=1024, retries=3, delay=5):
    """Call the LLM via OpenRouter with simple retry/backoff to handle rate limits."""
    for attempt in range(1, retries + 1):
        try:
            response = client.chat.completions.create(
                model=OPENROUTER_MODEL_NAME,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=max_tokens,
            )
            return response.choices[0].message.content.strip()
        except Exception as exc:
            if attempt == retries:
                raise ImpactReportError(f"The AI service could not be reached: {exc}")
            time.sleep(delay)


def parse_narrative_json(raw, report_title):
    """Parse the LLM's JSON response into the narrative sections, with a fallback."""
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)

    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {
            "title": report_title or "NGO Impact Report",
            "executive_summary": raw,
            "highlights": [],
            "impact_narrative": "",
            "looking_ahead": "",
        }

    return {
        "title": report_title or data.get("title") or "NGO Impact Report",
        "executive_summary": data.get("executive_summary", ""),
        "highlights": data.get("highlights") or [],
        "impact_narrative": data.get("impact_narrative", ""),
        "looking_ahead": data.get("looking_ahead", ""),
    }


def generate_narrative(client, summary, org_name, report_title):
    data_summary = build_data_summary_text(summary)
    org_label = org_name or "the organization"

    prompt = (
        "You are helping write a professional, donor-facing impact report for an NGO "
        f"called {org_label}, based on the field data summarized below.\n\n"
        f"{data_summary}\n\n"
        "Using only the information above, respond with a JSON object (no markdown, "
        "no code fences) with the following keys:\n"
        '- "title": a short, compelling report title\n'
        '- "executive_summary": a 3-5 sentence executive summary suitable for donors, '
        "highlighting the overall scale and reach of the work\n"
        '- "highlights": a list of 3-5 short strings, each describing one key achievement '
        "or notable pattern from the data\n"
        '- "impact_narrative": a 2-3 paragraph narrative (separate paragraphs with a blank '
        "line) discussing the impact of the programs, referencing the data where relevant, "
        "written in a warm but professional tone for donors\n"
        '- "looking_ahead": a short paragraph (3-4 sentences) about future opportunities or '
        "recommendations based on the data\n\n"
        "Do not invent any numbers, locations, or programs that are not present in the data "
        "above. Respond with valid JSON only."
    )

    raw = llm_generate(client, prompt, max_tokens=1500)
    return parse_narrative_json(raw, report_title)


def build_pdf(output_path, summary, narrative, charts, org_name, report_title):
    doc = SimpleDocTemplate(
        output_path, pagesize=letter,
        topMargin=0.75 * inch, bottomMargin=0.75 * inch,
        leftMargin=0.75 * inch, rightMargin=0.75 * inch,
    )
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "ReportTitle", parent=styles["Title"], fontSize=22,
        textColor=ACCENT_COLOR, spaceAfter=4,
    )
    org_style = ParagraphStyle(
        "OrgName", parent=styles["Normal"], fontSize=12,
        textColor=MUTED_COLOR, spaceAfter=2,
    )
    meta_style = ParagraphStyle(
        "Meta", parent=styles["Normal"], fontSize=9,
        textColor=MUTED_COLOR, spaceAfter=18,
    )
    heading_style = ParagraphStyle(
        "SectionHeading", parent=styles["Heading2"],
        textColor=ACCENT_COLOR, spaceBefore=18, spaceAfter=8,
    )
    chart_title_style = ParagraphStyle(
        "ChartTitle", parent=styles["Heading3"], spaceBefore=12, spaceAfter=4,
    )
    body_style = styles["BodyText"]
    bullet_style = ParagraphStyle(
        "Bullet", parent=body_style, leftIndent=14, spaceAfter=4,
    )
    footnote_style = ParagraphStyle(
        "Footnote", parent=styles["Normal"], fontSize=8, textColor=MUTED_COLOR,
    )

    elements = []

    title = report_title or narrative.get("title") or "NGO Impact Report"
    elements.append(Paragraph(title, title_style))
    if org_name:
        elements.append(Paragraph(org_name, org_style))

    meta_bits = [f"Generated on {datetime.now().strftime('%B %d, %Y')}"]
    if summary.get("date_range"):
        start, end = summary["date_range"]
        meta_bits.append(
            f"Reporting period: {start.strftime('%B %d, %Y')} - {end.strftime('%B %d, %Y')}"
        )
    elements.append(Paragraph(" &nbsp;|&nbsp; ".join(meta_bits), meta_style))

    if narrative.get("executive_summary"):
        elements.append(Paragraph("Executive Summary", heading_style))
        elements.append(Paragraph(narrative["executive_summary"], body_style))

    elements.append(Paragraph("Key Metrics at a Glance", heading_style))
    metrics_table_data = [["Metric", "Total", "Average per Record"]]
    for col, stats in summary["numeric_totals"].items():
        metrics_table_data.append([col, f"{stats['sum']:,.0f}", f"{stats['average']:,.1f}"])
    metrics_table_data.append(["Total records", f"{summary['row_count']:,}", "-"])

    metrics_table = Table(
        metrics_table_data, hAlign="LEFT", colWidths=[2.8 * inch, 1.6 * inch, 1.8 * inch]
    )
    metrics_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), ACCENT_COLOR),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ACCENT_LIGHT]),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    elements.append(metrics_table)

    if narrative.get("highlights"):
        elements.append(Paragraph("Highlights", heading_style))
        for item in narrative["highlights"]:
            elements.append(Paragraph(f"&bull; {item}", bullet_style))

    if charts:
        elements.append(PageBreak())
        elements.append(Paragraph("Program & Geographic Breakdown", heading_style))
        for chart in charts:
            elements.append(Paragraph(chart["title"], chart_title_style))
            elements.append(Image(
                chart["path"], width=chart["width"] * inch, height=chart["height"] * inch
            ))

    if narrative.get("impact_narrative"):
        elements.append(Paragraph("Impact Narrative", heading_style))
        for para in narrative["impact_narrative"].split("\n\n"):
            para = para.strip()
            if para:
                elements.append(Paragraph(para, body_style))
                elements.append(Spacer(1, 0.06 * inch))

    if narrative.get("looking_ahead"):
        elements.append(Paragraph("Looking Ahead", heading_style))
        elements.append(Paragraph(narrative["looking_ahead"], body_style))

    elements.append(Spacer(1, 0.3 * inch))
    elements.append(Paragraph(
        "This report was automatically generated from uploaded field data. "
        "Figures reflect the records contained in the source file.",
        footnote_style,
    ))

    doc.build(elements)


def generate_report(input_path, output_path, org_name="", report_title="", progress_callback=None):
    """Run the full pipeline and write the PDF report to output_path.

    Raises ImpactReportError if the report cannot be generated
    (e.g. unreadable file, missing API key).
    """
    def report(message):
        if progress_callback:
            progress_callback(message)

    report("Reading uploaded data...")
    df = load_data(input_path)

    report("Analyzing data...")
    summary = summarize_data(df)

    report("Building charts...")
    chart_dir = tempfile.mkdtemp(prefix="ngocharts_")
    charts = build_charts(summary, chart_dir)

    client = configure_openrouter()

    report("Generating narrative with AI via OpenRouter...")
    narrative = generate_narrative(client, summary, org_name, report_title)

    report(f"Building PDF report: {output_path}")
    build_pdf(output_path, summary, narrative, charts, org_name, report_title)

    for chart in charts:
        try:
            os.remove(chart["path"])
        except OSError:
            pass
    try:
        os.rmdir(chart_dir)
    except OSError:
        pass

    return output_path


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 impact_report.py <data_file.csv|.xlsx> [output.pdf]")
        sys.exit(1)

    input_path = sys.argv[1]
    if len(sys.argv) > 2:
        output_path = sys.argv[2]
    else:
        base = os.path.splitext(os.path.basename(input_path))[0]
        output_path = f"{safe_filename(base)}_impact_report.pdf"

    try:
        generate_report(input_path, output_path, progress_callback=print)
    except ImpactReportError as exc:
        print(f"\n{exc}")
        sys.exit(1)

    print("\nDone! Report saved to", output_path)


if __name__ == "__main__":
    load_dotenv()
    main()
