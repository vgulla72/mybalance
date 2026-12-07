"""Sample data generator (F0.3): a multi-timezone professional.

Run with: python -m mybalance.generator --scenario persona --out data/sample/persona/
"""

from mybalance.generator.core import SCENARIOS, Dataset, generate

__all__ = ["SCENARIOS", "Dataset", "generate"]
