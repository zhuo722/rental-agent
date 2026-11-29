#!/bin/sh
# Start the web app on http://127.0.0.1:8000
cd "$(dirname "$0")/.." && PYTHONPATH=src exec .venv/bin/python -m rental_agent.ui.server
