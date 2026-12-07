"""FMCSA Hours of Service compliance auditor for property-carrying CMV drivers.

Educational tool only. Not legal advice and not an ELD.
"""

from hos_auditor.engine import analyze
from hos_auditor.models import AnalysisResult, DutyLog, DutyStatus, Event
from hos_auditor.parsing import LogValidationError, parse_csv, parse_json

__all__ = [
    "AnalysisResult",
    "DutyLog",
    "DutyStatus",
    "Event",
    "LogValidationError",
    "analyze",
    "parse_csv",
    "parse_json",
]

__version__ = "1.0.0"
