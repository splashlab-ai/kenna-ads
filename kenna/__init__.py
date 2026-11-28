"""Expose the standalone skill's Python package to source-checkout callers."""
from pathlib import Path

runtime = Path(__file__).resolve().parents[1] / "skills" / "launch-meta-ads" / "scripts" / "kenna"
__path__ = [str(runtime)]
