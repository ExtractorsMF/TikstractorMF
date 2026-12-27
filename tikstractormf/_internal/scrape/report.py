"""Compatibility shim: canonical report location for ExtractorsMF layout."""
from tikstractormf._internal.scraping.reports import ScrapeReport, _finish_report, _warn

__all__ = ["ScrapeReport", "_finish_report", "_warn"]
