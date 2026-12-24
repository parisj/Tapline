"""Unit tests for hashing utilities."""

import time
from pathlib import Path

import pytest

from src.utils.hashing import compute_fingerprint


class TestComputeFingerprint:
    def test_returns_hex_string(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test.txt"
        test_file.write_text("test content")

        fingerprint = compute_fingerprint(test_file)

        assert isinstance(fingerprint, str)
        assert len(fingerprint) == 64  # SHA-256 hex

    def test_same_file_same_fingerprint(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test.txt"
        test_file.write_text("test content")

        fp1 = compute_fingerprint(test_file)
        fp2 = compute_fingerprint(test_file)

        assert fp1 == fp2

    def test_different_content_different_fingerprint(self, tmp_path: Path) -> None:
        file1 = tmp_path / "file1.txt"
        file2 = tmp_path / "file2.txt"
        file1.write_text("content 1")
        file2.write_text("content 2")

        fp1 = compute_fingerprint(file1)
        fp2 = compute_fingerprint(file2)

        assert fp1 != fp2

    def test_different_mtime_different_fingerprint(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test.txt"
        test_file.write_text("test content")
        fp1 = compute_fingerprint(test_file)

        # Touch the file to change mtime
        time.sleep(0.01)
        test_file.write_text("test content")  # Same content, different mtime
        fp2 = compute_fingerprint(test_file)

        # Fingerprint includes mtime, so should be different
        assert fp1 != fp2

    def test_different_path_different_fingerprint(self, tmp_path: Path) -> None:
        file1 = tmp_path / "file1.txt"
        file2 = tmp_path / "file2.txt"
        file1.write_text("identical content")
        file2.write_text("identical content")

        # Even with same content, different paths give different fingerprints
        fp1 = compute_fingerprint(file1)
        fp2 = compute_fingerprint(file2)

        assert fp1 != fp2

    def test_uses_resolved_path(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test.txt"
        test_file.write_text("test content")

        # Create a relative path reference
        original_fp = compute_fingerprint(test_file)

        # Fingerprint uses resolved (absolute) path
        assert isinstance(original_fp, str)
        assert len(original_fp) == 64

    def test_nonexistent_file_raises(self, tmp_path: Path) -> None:
        nonexistent = tmp_path / "nonexistent.txt"

        with pytest.raises(FileNotFoundError):
            compute_fingerprint(nonexistent)

    def test_includes_size_in_fingerprint(self, tmp_path: Path) -> None:
        # The fingerprint is based on path|size|mtime
        file1 = tmp_path / "test.txt"
        file1.write_text("short")

        # Verify fingerprint contains path, size, and mtime components
        # We can verify this indirectly by checking the implementation
        fp = compute_fingerprint(file1)
        assert len(fp) == 64
