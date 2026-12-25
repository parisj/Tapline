"""The colours of the design system are readable in both themes."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

TOKENS = Path("src/visualization/static/css/tokens.css").read_text(encoding="utf-8")
LIGHT, DARK = TOKENS.split("@media (prefers-color-scheme: dark)")


def colours(css: str) -> dict[str, str]:
    return dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", css))


def luminance(colour: str) -> float:
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(one: str, other: str) -> float:
    low, high = sorted((luminance(one), luminance(other)))
    return (high + 0.05) / (low + 0.05)


def test_contrast_of_black_on_white_is_21() -> None:
    assert contrast("#000000", "#ffffff") == pytest.approx(21)


@pytest.mark.parametrize("theme", [LIGHT, DARK], ids=["light", "dark"])
@pytest.mark.parametrize("ink", ["text", "muted", "accent", "data", "hot"])
@pytest.mark.parametrize("ground", ["surface", "ground", "selected"])
def test_text_is_readable(theme: str, ink: str, ground: str) -> None:
    palette = colours(theme)

    assert contrast(palette[ink], palette[ground]) >= 4.5


@pytest.mark.parametrize("theme", [LIGHT, DARK], ids=["light", "dark"])
def test_what_needs_somebody_stands_out_by_brightness_alone(theme: str) -> None:
    palette = colours(theme)

    for ordinary in ("text", "data", "muted"):
        assert contrast(palette["hot"], palette[ordinary]) >= 1.7


def test_both_themes_define_the_same_colours() -> None:
    assert colours(LIGHT).keys() == colours(DARK).keys()
