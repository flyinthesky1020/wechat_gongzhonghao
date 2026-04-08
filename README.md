<div align="center">

# WeChat Official Account Article Exporter

Export WeChat Official Account articles to Markdown or PDF with QR-code login, batch scraping, and a local web UI.

[中文](./README.zh-CN.md) | English

![Python](https://img.shields.io/badge/Python-3.8%2B-blue)
![Flask](https://img.shields.io/badge/Flask-3.0-lightgrey)
![Playwright](https://img.shields.io/badge/Playwright-Chromium-green)
![Platform](https://img.shields.io/badge/Platform-macOS%20%7C%20Chromium-lightgrey)

</div>

## Features

- QR-code login for the WeChat Official Account platform
- Search public accounts by name
- Batch export articles by time range
- Export a single article by URL
- Save each article as Markdown or PDF
- Try to capture article metadata, engagement stats, and comments
- Pause, resume, and cancel long-running batch jobs from the UI

## Screenshots

- Web UI: local browser workflow for login, account search, and export
- Export formats: Markdown for editing workflows, PDF for browser-rendered reading copies

## Quick Start

### Requirements

- Python 3.8+
- macOS or another environment that supports Playwright Chromium

### Install

```bash
./setup.sh
```

This will:

- create a local `venv`
- install Python dependencies from `requirements.txt`
- install Playwright Chromium

### Run

```bash
./start.sh
```

If port `5000` is already in use:

```bash
PORT=5001 ./start.sh
```

The app opens automatically in your browser. Default address:

[http://127.0.0.1:5000](http://127.0.0.1:5000)

## Usage

1. Open the homepage and log in by scanning the QR code.
2. Search for a target public account and select it.
3. Choose a time range.
4. Export a single article or start a batch export.
5. Choose the output format: `Markdown` or `PDF`.
6. Find exported files under `output/`.

## Export Formats

### Markdown

Good for knowledge bases, Obsidian, and Git-based editing workflows.

Includes:

- YAML frontmatter
- title
- body converted to Markdown
- comments section when available

### PDF

Rendered through the browser to preserve article flow and image placement as much as possible.

## Project Structure

```text
app/
  auth.py              Playwright session and authenticated request management
  crawler.py           Account search, article list fetch, article and comment scraping
  converter.py         Markdown / PDF export conversion and saving
  main.py              Flask web server and API routes
  templates/index.html Frontend UI
docs/
  setup-guide.md       Legacy Charles Proxy cookie-based setup guide
setup.sh               Bootstraps venv, dependencies, and Playwright browser
start.sh               Starts the local server
output/                Export output directory (git-ignored)
```

## Manual Installation

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

## Notes

- This is a local tool, not a hosted service.
- It depends on WeChat platform APIs and page structure, so upstream changes may require code updates.
- Comments, read counts, and like counts are best-effort only.
- Batch scraping includes retry and rate-limit backoff logic, but platform limits can still be triggered.
- PDF export aims to stay visually close to the original article, but it is not guaranteed to be pixel-perfect.

## Legacy Cookie Workflow

[`docs/setup-guide.md`](./docs/setup-guide.md) documents the older Charles Proxy cookie-based workflow.

The current recommended flow is:

- Playwright QR-code login
- reuse the browser session for authenticated requests
