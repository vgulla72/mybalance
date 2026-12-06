"""Insight engine (F2.1): finds real, worth-acting-on patterns and ignores noise."""

from mybalance.insights.engine import Insight, run, run_frame
from mybalance.insights.settings import EngineSettings, load_settings

__all__ = ["EngineSettings", "Insight", "load_settings", "run", "run_frame"]
