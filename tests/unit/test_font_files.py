"""The fonts the site ships: small, complete and with their licence texts."""

import re
from pathlib import Path

PUBLIC = Path(__file__).resolve().parents[2] / "frontend" / "public"
FONTS = PUBLIC / "fonts"
INDEX_CSS = PUBLIC.parent / "src" / "index.css"
MAX_TOTAL_BYTES = 250_000
MAX_FILE_BYTES = 40_000


def _font_files() -> list[Path]:
    return sorted(FONTS.glob("*.woff2"))


def test_fonts_stay_small():
    """Latin and the UI's symbols only; the full files were about 850 KB."""
    sizes = {font.name: font.stat().st_size for font in _font_files()}
    assert sum(sizes.values()) <= MAX_TOTAL_BYTES, sizes
    assert max(sizes.values()) <= MAX_FILE_BYTES, sizes


def test_every_font_file_is_a_used_woff2():
    used = set(re.findall(r"url\('/fonts/([^']+)'\)", INDEX_CSS.read_text(encoding="utf-8")))
    assert used == {font.name for font in _font_files()}
    for font in _font_files():
        assert font.read_bytes()[:4] == b"wOF2", font.name


def test_each_font_family_ships_its_licence():
    for family in {font.name.split("-")[0] for font in _font_files()}:
        licence = (FONTS / f"{family}-OFL.txt").read_text(encoding="utf-8")
        assert licence.startswith("Copyright")
        assert "SIL OPEN FONT LICENSE Version 1.1" in licence
