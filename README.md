# NGO Impact Report Tool

A web app that turns a spreadsheet of field data &mdash; patients treated,
locations, dates, program names, and similar records &mdash; into a polished,
donor-ready PDF impact report. The data is summarized automatically and an
LLM (via [OpenRouter](https://openrouter.ai/)) writes the narrative sections.

## Features

- 📤 Upload field data as a `.csv`, `.xlsx`, or `.xls` file
- 📊 Automatically detects numeric metrics, dates, and category columns
  (e.g. program, location) and computes totals and breakdowns
- 📈 Generates bar charts for the top metrics by program/location/etc.
- 🤖 Uses an LLM (via OpenRouter) to write an executive summary, highlights,
  impact narrative, and "looking ahead" section based only on the uploaded data
- 📑 Compiles everything into a clean, formatted PDF report

## Requirements

- Python 3.9+
- An [OpenRouter](https://openrouter.ai/) API key

## Installation

1. Clone or download this repository:

   ```bash
   git clone <repository-url>
   cd ngo-impact-report-tool
   ```

2. Create and activate a virtual environment:

   ```bash
   python3 -m venv venv
   source venv/bin/activate
   ```

3. Install the dependencies:

   ```bash
   pip install -r requirements.txt
   ```

4. Create a `.env` file in the project root with your OpenRouter API key:

   ```bash
   OPENROUTER_API_KEY=your_openrouter_api_key_here
   ```

## Usage

### Web interface

Start the Flask app:

```bash
python3 app.py
```

Then open [http://127.0.0.1:5000](http://127.0.0.1:5000) in your browser:

1. (Optional) Enter your organization name and a report title.
2. Upload a `.csv` or `.xlsx`/`.xls` file containing your field data.
3. Click **Generate Report**.

After a minute or so, your browser will download the finished PDF report.
A sample file, `sample_data.csv`, is included for testing.

### Command line

```bash
python3 impact_report.py <data_file.csv|.xlsx> [output.pdf]
```

For example:

```bash
python3 impact_report.py sample_data.csv impact_report.pdf
```

## Data format

The tool works with any spreadsheet that has a header row. It automatically
classifies each column as:

- **Numeric** &mdash; e.g. `Patients Treated`, `Meals Distributed`. Totals and
  averages are computed for each numeric column.
- **Date** &mdash; the first recognizable date column is used to determine the
  reporting period.
- **Categorical** &mdash; e.g. `Program`, `Location`. Columns with a small
  number of unique values (2-25) are used to break down the top numeric
  metrics (charts and tables).

## Configuration

| Setting | Location | Description |
| --- | --- | --- |
| `OPENROUTER_API_KEY` | `.env` | Your OpenRouter API key (required) |
| `OPENROUTER_MODEL_NAME` | `impact_report.py` | The LLM model used for the narrative (default: `google/gemini-2.5-flash`) |

## Project Structure

```
ngo-impact-report-tool/
├── app.py                # Flask web interface
├── impact_report.py      # Data analysis, AI narrative, and PDF generation
├── templates/
│   └── index.html        # Web UI page
├── static/
│   └── style.css         # Web UI styling
├── sample_data.csv       # Example field data for testing
├── requirements.txt       # Python dependencies
├── .env                   # API keys (not committed)
└── README.md
```

## License

This project is provided as-is for personal and educational use.
