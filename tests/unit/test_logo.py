"""The logo is drawn in four files and the icon. It is the same everywhere, a circle, and its halves meet."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
STATIC = ROOT / "src/visualization/static"
PLACES = (STATIC / "index.html", ROOT / "docs/images/banner-light.svg", ROOT / "docs/images/banner-dark.svg")
SHAPE = re.compile(r'viewBox="4 4 56 56"[^>]*>(?:\s*<style>.*?</style>\s*)?<path[^>]* ?d="([^"]+)"', re.DOTALL)
ARC = re.compile(r"A([\d.]+) ")
EDGE = 28.0
CORNERS_APART = 54 * 2**0.5


def _shape(path: Path) -> str:
    found = SHAPE.search(path.read_text(encoding="utf-8"))
    assert found, f"no logo in {path.name}"
    return found[1]


@pytest.mark.parametrize("place", PLACES, ids=lambda path: path.name)
def test_the_logo_is_the_same_everywhere(place: Path) -> None:
    assert _shape(place) == _shape(STATIC / "logo.svg")


@pytest.mark.parametrize("name", ["logo.svg", "favicon.svg"])
def test_every_part_of_the_logo_ends_at_the_same_circle(name: str) -> None:
    parts = [part for part in _shape(STATIC / name).split("Z") if part]

    assert len(parts) in {4, 6}
    assert all(EDGE in map(float, ARC.findall(part)) for part in parts)


@pytest.mark.parametrize("name", ["logo.svg", "favicon.svg"])
def test_the_halves_of_the_logo_share_a_stroke(name: str) -> None:
    radii = sorted({float(radius) for radius in ARC.findall(_shape(STATIC / name))} - {EDGE})
    middle_of_the_outer = (radii[-1] + radii[-2]) / 2

    assert 2 * middle_of_the_outer == pytest.approx(CORNERS_APART, abs=0.02)
