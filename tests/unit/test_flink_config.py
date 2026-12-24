"""flink.toml: how measurements are summed up."""

from __future__ import annotations

from pathlib import Path

from src.flink.config import FlinkConfig, load_flink_config


def test_what_the_file_does_not_say_has_its_default(tmp_path: Path) -> None:
    path = tmp_path / "flink.toml"
    path.write_text("")

    assert load_flink_config(path) == FlinkConfig(60, 10, "tapline-flink", "")


def test_all_settings_are_read(tmp_path: Path) -> None:
    path = tmp_path / "flink.toml"
    path.write_text(
        "[windows]\ntumbling_size_sec = 300\nallowed_lateness_sec = 5\n"
        '[kafka]\nconsumer_group = "mine"\nbootstrap_servers = "broker:9092"\n'
    )

    assert load_flink_config(path) == FlinkConfig(300, 5, "mine", "broker:9092")


def test_a_file_of_an_earlier_version_still_works(tmp_path: Path) -> None:
    path = tmp_path / "flink.toml"
    path.write_text('[execution]\nparallelism = 4\n[state]\nbackend = "rocksdb"\n[windows]\ntumbling_size_sec = 30\n')

    assert load_flink_config(path).tumbling_size_sec == 30


def test_the_shipped_file_can_be_read() -> None:
    assert load_flink_config(Path("src/config/flink.toml")).kafka_bootstrap_servers == "kafka:9093"
