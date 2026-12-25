"""The logo is drawn in four files. It has to be the same in all of them, and its halves have to meet, also in the icon."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
STATIC = ROOT / "src/visualization/static"
PLACES = (STATIC / "index.html", ROOT / "docs/images/banner-light.svg", ROOT / "docs/images/banner-dark.svg")
SHAPE = re.compile(r'viewBox="4 4 56 56"[^>]*><path[^>]* ?d="([^"]+)"')


def _shape(path: Path) -> str:
    found = SHAPE.search(path.read_text(encoding="utf-8"))
    assert found, f"no logo in {path.name}"
    return found[1]


@pytest.mark.parametrize("place", PLACES, ids=lambda path: path.name)
def test_the_logo_is_the_same_everywhere(place: Path) -> None:
    assert _shape(place) == _shape(STATIC / "logo.svg")


@pytest.mark.parametrize("name", ["logo.svg", "favicon.svg"])
def test_the_halves_of_the_logo_share_a_stroke(name: str) -> None:
    arcs = re.findall(r"M([\d.]+) [\d.]+A([\d.]+)", (STATIC / name).read_text(encoding="utf-8"))
    corners = {float(x) for x, _ in arcs}
    outer = max(float(radius) for _, radius in arcs)
    between = (max(corners) - min(corners)) * 2**0.5

    assert between == pytest.approx(2 * outer, abs=0.02)
