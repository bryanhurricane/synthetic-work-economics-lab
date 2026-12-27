"""Reproducible Markdown and JSON report generation from persisted records."""

from .json_report import render_comparison_json, render_run_json
from .markdown import render_comparison_markdown, render_run_markdown

__all__ = [
    "render_comparison_json",
    "render_comparison_markdown",
    "render_run_json",
    "render_run_markdown",
]
