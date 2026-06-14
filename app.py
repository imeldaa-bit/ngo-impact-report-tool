"""
Flask web interface for the NGO Impact Report Tool.

Lets an NGO worker upload a CSV or Excel file of field data, generates a
donor-ready PDF impact report using impact_report.py, and serves it back
as a download.
"""

import os
import tempfile

from dotenv import load_dotenv
from flask import Flask, after_this_request, render_template, request, send_file
from werkzeug.utils import secure_filename

from impact_report import ImpactReportError, generate_report, safe_filename

load_dotenv()

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB

ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xls"}


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/generate", methods=["POST"])
def generate():
    org_name = request.form.get("org_name", "").strip()
    report_title = request.form.get("report_title", "").strip()
    form_values = {"org_name": org_name, "report_title": report_title}

    uploaded_file = request.files.get("data_file")
    if not uploaded_file or uploaded_file.filename == "":
        return render_template(
            "index.html", error="Please choose a CSV or Excel file to upload.", **form_values
        ), 400

    filename = secure_filename(uploaded_file.filename)
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        return render_template(
            "index.html",
            error="Unsupported file type. Please upload a .csv, .xlsx, or .xls file.",
            **form_values,
        ), 400

    tmp_dir = tempfile.mkdtemp(prefix="ngoreport_")
    input_path = os.path.join(tmp_dir, filename)
    uploaded_file.save(input_path)

    output_filename = f"{safe_filename(report_title or org_name or 'ngo_impact_report')}.pdf"
    output_path = os.path.join(tmp_dir, output_filename)

    try:
        generate_report(input_path, output_path, org_name=org_name, report_title=report_title)
    except ImpactReportError as exc:
        return render_template("index.html", error=str(exc), **form_values), 400
    except Exception:
        return render_template(
            "index.html",
            error="Something went wrong while generating the report. Please try again.",
            **form_values,
        ), 500
    finally:
        try:
            os.remove(input_path)
        except OSError:
            pass

    @after_this_request
    def cleanup(response):
        try:
            os.remove(output_path)
        except OSError:
            pass
        try:
            os.rmdir(tmp_dir)
        except OSError:
            pass
        return response

    return send_file(output_path, as_attachment=True, download_name=output_filename)


if __name__ == "__main__":
    app.run(debug=True)
