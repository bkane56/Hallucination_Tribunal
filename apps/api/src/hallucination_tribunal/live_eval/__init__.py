"""Opt-in Phase E.4 live-model evaluation harness.

Isolated from ordinary unit tests. Paid live runs require explicit authorization.
"""

from hallucination_tribunal.live_eval.runner import LiveEvalRunner, LiveEvalSummary

__all__ = ["LiveEvalRunner", "LiveEvalSummary"]
