"""The included processors measure what they say: small images whose right answer can be worked out by hand."""

from __future__ import annotations

import json
import types
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np
import pytest

from src.algorithms.cv import blob_detection
from src.algorithms.image import ImageError, decode_image
from src.algorithms.registry import PROCESSORS, build_default_registry

if TYPE_CHECKING:
    from src.domain.results import ProcessorResult

VERSIONS = dict(PROCESSORS.keys())
# Those of model_yolo_segmentation are in test_models_yolo_segmentation.py: it needs a stand-in for the model.
ON_IMAGES = ["blob_detection", "contour_analysis", "edge_detection", "histogram_analysis", "image_quality"]


def png(image: np.ndarray) -> bytes:
    return cv2.imencode(".png", image)[1].tobytes()


def result_of(name: str, image: np.ndarray | bytes, **settings: dict[str, Any]) -> ProcessorResult:
    processor = build_default_registry().create(name, VERSIONS[name])
    processor.initialize(settings)
    return processor.run(image if isinstance(image, bytes) else png(image), settings)


def measure(name: str, image: np.ndarray | bytes, **settings: dict[str, Any]) -> dict[str, Any]:
    return {key: found.value for key, found in (result_of(name, image, **settings).metrics or {}).items()}


def flat(value: int, height: int = 100, width: int = 100) -> np.ndarray:
    return np.full((height, width), value, np.uint8)


def halves(left: int, right: int) -> np.ndarray:
    """Return an image with an upright edge in the middle."""
    image = flat(left)
    image[:, 50:] = right
    return image


def rectangle(ground: int, colour: int) -> np.ndarray:
    """Return 80 by 50 pixels of one colour. Its centre is at 79.5, 74.5."""
    image = flat(ground, 200, 200)
    image[50:100, 40:120] = colour
    return image


def grain(mean: float, spread: float, size: int = 200) -> np.ndarray:
    return np.clip(np.random.default_rng(1).normal(mean, spread, (size, size)), 0, 255).astype(np.uint8)


class TestFilesThatAreNoImages:
    @pytest.mark.parametrize("name", ON_IMAGES)
    @pytest.mark.parametrize("cut", [0, 20, 0.5, 0.99])
    def test_the_task_fails(self, name: str, cut: float) -> None:
        whole = png(grain(100, 30))
        part = whole[: int(len(whole) * cut) if isinstance(cut, float) else cut]

        with pytest.raises(ImageError, match="empty" if not part else "cannot be decoded"):
            result_of(name, part)

    def test_the_message_names_the_problem(self) -> None:
        with pytest.raises(ImageError, match="The file is empty"):
            decode_image(b"")
        with pytest.raises(ImageError, match=r"The image cannot be decoded: 11 bytes that begin with 'hello world'"):
            decode_image(b"hello world")


class TestOtherKindsOfImages:
    """All are read as 8 bits per channel, without transparency."""

    @pytest.mark.parametrize("name", ON_IMAGES)
    def test_grey_and_colour_files_of_the_same_picture_agree(self, name: str) -> None:
        grey = rectangle(30, 200)

        assert measure(name, grey) == measure(name, cv2.cvtColor(grey, cv2.COLOR_GRAY2BGR))

    @pytest.mark.parametrize("name", ON_IMAGES)
    def test_16_bits_are_scaled_to_8(self, name: str) -> None:
        grey = rectangle(30, 200)

        assert measure(name, grey.astype(np.uint16) * 257) == measure(name, grey)

    @pytest.mark.parametrize("name", ON_IMAGES)
    def test_transparency_is_left_out(self, name: str) -> None:
        grey = rectangle(30, 200)
        clear = cv2.cvtColor(grey, cv2.COLOR_GRAY2BGRA)
        clear[..., 3] = 7

        assert measure(name, clear) == measure(name, grey)

    @pytest.mark.parametrize("name", ON_IMAGES)
    @pytest.mark.parametrize("shape", [(1, 1), (1, 7), (2, 2), (3, 3)])
    def test_very_small_images_work(self, name: str, shape: tuple[int, int]) -> None:
        for settings in ({}, {"detector": {"method": "sobel"}}, {"detector": {"method": "laplacian"}}):
            if settings and name != "edge_detection":
                continue
            numbers = [value for value in measure(name, flat(90, *shape), **settings).values() if value is not None]
            assert all(np.isfinite(value) for value in numbers if isinstance(value, float))


class TestEdges:
    @pytest.mark.parametrize("method", ["canny", "sobel", "laplacian"])
    def test_the_orientation_is_the_one_of_the_edge(self, method: str) -> None:
        """Across an upright edge the brightness changes sideways. The edge itself points up: 90 degrees."""
        falling = np.fromfunction(lambda y, x: np.where(x > y, 220, 20), (100, 100)).astype(np.uint8)
        pictures = {90: halves(20, 220), 0: halves(20, 220).T, 135: falling, 45: falling[:, ::-1]}

        found = {
            angle: measure("edge_detection", image, detector={"method": method})["dominant_orientation"]
            for angle, image in pictures.items()
        }

        assert found == {angle: angle for angle in pictures}

    def test_the_longer_edges_decide(self) -> None:
        wide = flat(20)
        wide[40:50, 10:90] = 220  # 80 along, 10 up

        assert measure("edge_detection", wide)["dominant_orientation"] == 0

    @pytest.mark.parametrize("method", ["canny", "sobel", "laplacian"])
    @pytest.mark.parametrize("image", [flat(128), np.random.default_rng(0).integers(126, 131, (100, 100), np.uint8)])
    def test_a_blank_image_has_no_edges_and_no_orientation(self, method: str, image: np.ndarray) -> None:
        with np.errstate(all="raise"):
            assert measure("edge_detection", image, detector={"method": method}) == {
                "edge_density": 0.0,
                "edge_count": 0,
                "edge_detection_passed": False,
            }

    def test_an_edge_inside_of_another_counts_too(self) -> None:
        nested = flat(0, 200, 200)
        cv2.rectangle(nested, (20, 20), (180, 180), 255, -1)
        cv2.rectangle(nested, (80, 80), (120, 120), 0, -1)

        assert measure("edge_detection", nested)["edge_count"] == 2

    def test_density_is_the_share_of_edge_pixels(self) -> None:
        # Canny marks one pixel per row of an upright edge: 100 of 10,000.
        assert measure("edge_detection", halves(20, 220))["edge_density"] == 0.01


class TestHistogram:
    @pytest.mark.parametrize("value", [0, 1, 128, 254, 255])
    def test_one_grey_level_is_one_peak(self, value: int) -> None:
        found = measure("histogram_analysis", flat(value))

        assert (found["histogram_peaks"], found["is_bimodal"]) == (1, False)
        assert (found["histogram_spread"], found["dynamic_range"]) == (0, 0)

    @pytest.mark.parametrize("levels", [(0, 255), (50, 200), (0, 128), (1, 254)])
    def test_two_grey_levels_are_two_peaks_and_two_groups(self, levels: tuple[int, int]) -> None:
        found = measure("histogram_analysis", halves(*levels))

        assert (found["histogram_peaks"], found["is_bimodal"]) == (2, True)
        assert found["histogram_spread"] == pytest.approx((levels[1] - levels[0]) / 2)
        assert found["dynamic_range"] == pytest.approx((levels[1] - levels[0]) / 255)

    def test_three_grey_levels_are_three_peaks(self) -> None:
        image = np.repeat(np.array([[20, 120, 240]], np.uint8), 30, axis=0)

        assert measure("histogram_analysis", image)["histogram_peaks"] == 3

    @pytest.mark.parametrize("bins", [32, 64, 128, 256])
    def test_grain_makes_no_peaks_of_its_own(self, bins: int) -> None:
        one = grain(120, 20)
        two = np.vstack([grain(50, 8), grain(200, 8)])
        even = np.random.default_rng(1).integers(0, 256, (600, 600), np.uint8)
        found = [measure("histogram_analysis", image, histogram={"num_bins": bins}) for image in (one, two, even)]

        assert [(one["histogram_peaks"], one["is_bimodal"]) for one in found] == [(1, False), (2, True), (0, False)]

    def test_a_small_group_beside_an_uneven_large_one_is_seen(self) -> None:
        """The two highest peaks belong to the same group here. The second group is lower than both."""
        columns = [100] * 40 + [108] * 6 + [118] * 38 + [230] * 16
        image = np.tile(np.array(columns, np.uint8), (100, 1))

        assert measure("histogram_analysis", image)["is_bimodal"] is True

    def test_the_threshold_ignores_lower_peaks(self) -> None:
        image = np.tile(np.array([50] * 80 + [200] * 20, np.uint8), (100, 1))  # The second is a quarter as high.

        def peaks(threshold: float) -> int:
            return measure("histogram_analysis", image, histogram={"peak_threshold": threshold})["histogram_peaks"]

        assert (peaks(0.2), peaks(0.3)) == (2, 1)

    def test_the_valley_decides_about_two_groups(self) -> None:
        # Between two groups of 40 % each lies a floor. Smoothed, it reaches about half of their height.
        columns = [90] * 40 + list(range(91, 150)) * 2 + [150] * 40
        image = np.tile(np.array(columns, np.uint8), (100, 1))

        def is_bimodal(threshold: float) -> bool:
            return measure("histogram_analysis", image, histogram={"bimodal_threshold": threshold})["is_bimodal"]

        assert (is_bimodal(0.1), is_bimodal(0.95)) == (True, False)

    def test_balance_of_the_colours(self) -> None:
        red = np.zeros((10, 10, 3), np.uint8)
        red[..., 2] = 255
        # Means of 100, 100 and 130: a spread of 14.14 around 110 is 12.86 %, taken twice from 1.
        warm = np.full((10, 10, 3), (100, 100, 130), np.uint8)

        assert measure("histogram_analysis", red)["channel_balance"] == 0
        assert measure("histogram_analysis", warm)["channel_balance"] == pytest.approx(0.7429, abs=1e-4)


class TestQuality:
    @pytest.mark.parametrize("spread", [5, 20])
    def test_noise_does_not_depend_on_the_brightness(self, spread: int) -> None:
        for mean in (90, 128, 170):
            found = measure("image_quality", grain(mean, spread))["noise_estimate"]
            assert found == pytest.approx(spread / 255, rel=0.05)

    def test_a_clean_edge_is_no_noise(self) -> None:
        assert measure("image_quality", halves(30, 220))["noise_estimate"] == pytest.approx(0, abs=1e-9)
        assert measure("image_quality", rectangle(30, 220))["noise_estimate"] < 0.001

    def test_noise_reaches_the_limit_of_the_shipped_settings(self) -> None:
        relaxed = {"min_sharpness": 0.0, "min_contrast": 0.0, "min_saturation": 0.0}

        assert measure("image_quality", grain(128, 10), thresholds=relaxed)["quality_passed"] is True
        assert measure("image_quality", grain(128, 40), thresholds=relaxed)["quality_passed"] is False

    def test_an_image_too_small_for_noise_has_none_and_does_not_pass(self) -> None:
        open_limits = {"min_sharpness": 0.0, "min_brightness": 0.0, "min_contrast": 0.0, "min_saturation": 0.0}
        found = measure("image_quality", flat(90, 2, 2), thresholds=open_limits)

        assert "noise_estimate" not in found
        assert found["quality_passed"] is False

    def test_brightness_contrast_and_saturation(self) -> None:
        found = measure("image_quality", halves(30, 220))
        assert (found["brightness"], found["contrast"], found["saturation"]) == (125, 95, 0)

        # (255 - 51) / 255 in half of the image, nothing in the other half
        pale = np.full((10, 10, 3), 90, np.uint8)
        pale[:5] = (51, 51, 255)
        assert measure("image_quality", pale)["saturation"] == pytest.approx(0.4, abs=1e-3)

    def test_sharpness_is_the_variance_of_the_laplacian(self) -> None:
        # 190 beside the edge, once up and once down, in 2 of 100 columns: 2 * 190 ** 2 / 100
        assert measure("image_quality", halves(30, 220))["sharpness"] == pytest.approx(722)


class TestContours:
    @pytest.mark.parametrize("method", ["otsu", "simple", "adaptive"])
    @pytest.mark.parametrize(("ground", "colour"), [(0, 255), (255, 0), (90, 160), (160, 90)])
    def test_light_and_dark_objects_are_measured(self, method: str, ground: int, colour: int) -> None:
        found = measure("contour_analysis", rectangle(ground, colour), detector={"threshold_method": method})

        assert found["contour_count"] == 1
        assert found["largest_contour_area"] == pytest.approx(80 * 50, abs=8)  # The noise filter rounds the corners.
        assert found["total_contour_area"] == found["largest_contour_area"]
        assert found["contour_centroid_xy"] == {"x": pytest.approx(79.5, abs=0.1), "y": pytest.approx(74.5, abs=0.1)}

    @pytest.mark.parametrize("method", ["otsu", "simple", "adaptive"])
    @pytest.mark.parametrize("value", [0, 1, 128, 255])
    def test_a_blank_image_has_no_objects(self, method: str, value: int) -> None:
        assert measure("contour_analysis", flat(value), detector={"threshold_method": method}) == {
            "contour_count": 0,
            "total_contour_area": 0,
            "contour_detected": False,
        }

    @pytest.mark.parametrize("method", ["otsu", "adaptive"])
    @pytest.mark.parametrize("spread", [1, 5, 10])
    def test_the_grain_of_an_empty_picture_is_no_object(self, method: str, spread: int) -> None:
        found = measure("contour_analysis", grain(128, spread), detector={"threshold_method": method})

        assert found["contour_count"] == 0

    @pytest.mark.parametrize(("objects", "area"), [("light", 200 * 200), ("dark", 80 * 50), ("auto", 80 * 50)])
    def test_the_brightness_of_the_objects_can_be_set(self, objects: str, area: int) -> None:
        found = measure("contour_analysis", rectangle(255, 0), detector={"objects": objects})

        assert found["largest_contour_area"] == pytest.approx(area, abs=8)

    def test_the_area_counts_pixels(self) -> None:
        """The outline runs through the middle of the pixels on the rim, so half of each would be missing."""
        ring = flat(0, 60, 60)
        ring[20:32, 20:32] = 255  # 144 pixels. Between the middles of the rim are 11 by 11, only 121.

        assert measure("contour_analysis", ring)["largest_contour_area"] == pytest.approx(144, abs=4)

    def test_a_circle_is_rounder_than_a_square_and_a_stick(self) -> None:
        circle, stick = flat(0, 200, 200), flat(0, 200, 200)
        cv2.circle(circle, (100, 100), 50, 255, -1)
        stick[95:105, 20:180] = 255
        round_, square, long = (
            measure("contour_analysis", image)["avg_contour_circularity"]
            for image in (circle, rectangle(0, 255)[:, 25:], stick)
        )

        assert round_ == pytest.approx(0.9, abs=0.05)
        assert long == pytest.approx(4 * np.pi * 159 * 9 / (2 * (159 + 9)) ** 2, abs=0.02)
        assert round_ > square > long


class TestBlobs:
    def test_number_diameter_and_centre(self) -> None:
        image = flat(230, 200, 300)
        cv2.circle(image, (60, 100), 20, 40, -1)
        cv2.circle(image, (200, 140), 30, 40, -1)

        found = measure("blob_detection", image)

        assert found["blob_count"] == 2
        assert found["avg_blob_size"] == pytest.approx(50, abs=1.5)  # diameters of 40 and 60
        assert found["blob_centroid_xy"] == {"x": pytest.approx(130, abs=0.5), "y": pytest.approx(120, abs=0.5)}

    def test_nothing_found_has_no_size_and_no_position(self) -> None:
        assert measure("blob_detection", flat(230)) == {"blob_count": 0, "detection_passed": False}

    @pytest.mark.parametrize(
        "levels",
        [
            {"min_threshold": 100, "max_threshold": 100},
            {"min_threshold": 10, "max_threshold": 20},
            {"min_threshold": 10, "max_threshold": 200, "threshold_step": 300},
        ],
    )
    def test_few_grey_levels_find_blobs_too(self, levels: dict[str, float]) -> None:
        assert measure("blob_detection", 255 - rectangle(0, 255), detector=levels)["blob_count"] == 1

    def test_the_highest_grey_level_is_tried(self) -> None:
        faint = flat(255)
        cv2.circle(faint, (50, 50), 20, 195, -1)

        def found(highest: float) -> int:
            levels = {"min_threshold": 180, "max_threshold": highest, "threshold_step": 10}
            return measure("blob_detection", faint, detector=levels)["blob_count"]

        assert (found(190), found(210)) == (0, 1)

    def test_light_blobs(self) -> None:
        light = {"blob_color": 255}

        assert measure("blob_detection", rectangle(0, 255), detector=light)["blob_count"] == 1
        assert measure("blob_detection", rectangle(0, 255), detector={"blob_color": 0})["blob_count"] == 0

    def test_the_way_over_the_graphics_card_gives_the_same(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Without a card this shows that both ways ask for the same steps, not that a card rounds the same."""

        class Card:
            def __init__(self, image: np.ndarray | None = None) -> None:
                self._image = image

            def upload(self, image: np.ndarray) -> None:
                self._image = image

            def download(self) -> np.ndarray:
                assert self._image is not None
                return self._image

        def gaussian(source: int, _target: int, size: tuple[int, int], sigma: float) -> types.SimpleNamespace:
            assert source == cv2.CV_8UC1
            return types.SimpleNamespace(apply=lambda card: Card(cv2.GaussianBlur(card.download(), size, sigma)))

        image = np.dstack([grain(120, 40), grain(140, 30), rectangle(255, 0)])
        on_processor = json.loads(result_of("blob_detection", image).artifacts[0].data)
        cuda = types.SimpleNamespace(
            cvtColor=lambda card, code: Card(cv2.cvtColor(card.download(), code)), createGaussianFilter=gaussian
        )
        monkeypatch.setattr(blob_detection.cv2, "cuda", cuda)
        monkeypatch.setattr(blob_detection.cv2, "cuda_GpuMat", Card, raising=False)
        monkeypatch.setattr(blob_detection.GPUContext, "use_opencv_cuda", True)

        on_card = json.loads(result_of("blob_detection", image).artifacts[0].data)

        assert (on_processor.pop("accelerator"), on_card.pop("accelerator")) == ("cpu", "gpu")
        assert on_card == on_processor


def _speck() -> np.ndarray:
    """Return a dark, stretched thing with a notch beside a round one, on light ground."""
    image = flat(230, 200, 300)
    cv2.circle(image, (60, 60), 20, 120, -1)
    image[100:140, 170:230] = 40
    image[100:115, 190:210] = 230
    return image


BARS = np.tile(np.array([50] * 60 + [120] * 8 + [200] * 32, np.uint8), (100, 1))
FAINT = halves(100, 130)
HALF = halves(100, 160)
FADING = np.where(np.arange(100) < 50, 20, np.linspace(30, 220, 100)[:, None]).astype(np.uint8)

# For every declared setting two values that have to measure something else on the same image
EFFECTS: dict[str, list[tuple[str, Any, Any, np.ndarray]]] = {
    "blob_detection": [
        ("detector.min_threshold", 10, 150, _speck()),
        ("detector.max_threshold", 100, 200, _speck()),
        ("detector.threshold_step", 10, 90, _speck()),
        ("detector.min_area", 100, 1500, _speck()),
        ("detector.max_area", 1000, 5000, _speck()),
        ("detector.min_circularity", 0.1, 0.8, _speck()),
        ("detector.min_convexity", 0.5, 0.95, _speck()),
        ("detector.min_inertia_ratio", 0.01, 0.9, _speck()),
        ("detector.filter_by_color", True, False, 255 - _speck()),
        ("detector.blob_color", 0, 255, _speck()),
        ("algorithm.min_blob_count", 1, 5, _speck()),
    ],
    "contour_analysis": [
        ("detector.min_contour_area", 100, 5000, rectangle(0, 255)),
        ("detector.max_contour_area", 300, 5000, rectangle(0, 255)),
        ("detector.threshold_method", "otsu", "simple", rectangle(0, 100)),
        ("detector.threshold_value", 90, 110, rectangle(0, 100)),
        ("detector.objects", "light", "dark", rectangle(0, 255)),
        ("detector.min_contrast", 20, 40, rectangle(100, 130)),
        ("algorithm.min_contour_count", 1, 2, rectangle(0, 255)),
    ],
    "edge_detection": [
        ("detector.method", "canny", "sobel", halves(20, 220)),
        ("detector.canny_threshold1", 10, 200, FADING),
        ("detector.canny_threshold2", 100, 200, HALF),
        ("detector.min_step", 20, 40, FAINT),
        ("detector.sobel_ksize", 3, 7, halves(20, 220)),
        ("algorithm.min_edge_density", 0.01, 0.5, halves(20, 220)),
    ],
    "histogram_analysis": [
        ("histogram.num_bins", 256, 64, BARS),
        ("histogram.peak_threshold", 0.1, 0.4, BARS),
        ("histogram.bimodal_threshold", 0.1, 1.0, BARS),
    ],
    "image_quality": [
        ("thresholds.min_sharpness", 0, 1e6, grain(128, 30)),
        ("thresholds.min_brightness", 0, 140, grain(128, 30)),
        ("thresholds.max_brightness", 255, 120, grain(128, 30)),
        ("thresholds.min_contrast", 0, 40, grain(128, 30)),
        ("thresholds.max_noise", 1, 0.05, grain(128, 30)),
        ("thresholds.min_saturation", 0, 0.5, grain(128, 30)),
    ],
    "analysis_probe": [
        ("pass_threshold", 0.0, 1.0, flat(0)),
        ("event_count", 1, 2, flat(0)),
    ],
}
# What the others need so that the setting that is looked at decides
COMPANIONS = {
    "detector.threshold_value": {"detector": {"threshold_method": "simple"}},
    "detector.sobel_ksize": {"detector": {"method": "sobel"}},
    "detector.min_step": {"detector": {"method": "sobel"}},
    "detector.canny_threshold1": {"detector": {"canny_threshold2": 200}},
    "detector.canny_threshold2": {"detector": {"canny_threshold1": 10}},
    "detector.max_contour_area": {"detector": {"min_contour_area": 0}},
}


@pytest.mark.parametrize(
    ("name", "setting", "one", "other", "image"),
    [pytest.param(name, *effect, id=f"{name}-{effect[0]}") for name, effects in EFFECTS.items() for effect in effects],
)
def test_every_setting_has_an_effect(name: str, setting: str, one: object, other: object, image: np.ndarray) -> None:
    section, _, key = setting.rpartition(".")

    def with_value(value: object) -> dict[str, Any]:
        base: dict[str, Any] = {"thresholds": {"min_saturation": 0, "max_noise": 1}} if name == "image_quality" else {}
        settings = {**base, **COMPANIONS.get(setting, {})}
        settings = {**settings, section: {**settings.get(section, {}), key: value}} if section else {key: value}
        return measure(name, image, **settings)

    assert with_value(one) != with_value(other)


def test_no_setting_is_left_out_above() -> None:
    registry = build_default_registry()
    declared = {name: {s.name for s in registry.create(name, VERSIONS[name]).settings} for name in EFFECTS}

    assert {name: {effect[0] for effect in effects} for name, effects in EFFECTS.items()} == declared
