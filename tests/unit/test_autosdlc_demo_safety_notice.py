"""Independently authored source-level acceptance for the no-spend demo pilot.

This checks literal, unconditional JSX placement in the Start Here panel.
It is not a substitute for browser rendering or accessibility verification.
"""

from pathlib import Path
import re


SOURCE = Path(__file__).resolve().parents[2] / "frontend/src/components/StartHerePanel.tsx"
NOTICE = "Use synthetic test data only. Never enter real personal or payment data."


def _assert_safety_notice(source: str) -> None:
    panel = re.search(
        r'return\s*\(\s*<section\b[^>]*\bid="intro-panel"[^>]*>(.*?)</section>\s*\);',
        source,
        flags=re.DOTALL,
    )
    assert panel, "Start Here must return the intro panel section"
    # Require ordinary, visible, literal paragraph content between the two
    # existing direct paragraphs. A comment, string, hidden element, or
    # conditional interpolation cannot fulfill this source-level contract.
    visible_notice = re.search(
        r'<p className="intro-panel-text" data-testid="intro-panel-about">[^{}]*?</p>\s*'
        r'<p className="intro-panel-text" data-testid="intro-panel-safety-notice">\s*([^{<>}]+?)\s*</p>\s*'
        r'<p className="intro-panel-text" data-testid="intro-panel-author">',
        panel.group(1),
        flags=re.DOTALL,
    )
    assert visible_notice, "Start Here must display the unconditional safety notice paragraph"
    assert " ".join(visible_notice.group(1).split()) == NOTICE


def test_start_here_displays_synthetic_data_safety_notice() -> None:
    _assert_safety_notice(SOURCE.read_text(encoding="utf-8"))
