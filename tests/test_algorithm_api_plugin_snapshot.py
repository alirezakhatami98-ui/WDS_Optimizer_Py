"""Tests for bounded, non-executing plugin source acquisition."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.plugin_metadata import (
    PluginMetadataError,
    parse_plugin_metadata_bytes,
)
from wds_optimizer.algorithm_api.plugin_snapshot import (
    MAX_PLUGIN_SOURCE_BYTES,
    PluginSourceError,
    decode_plugin_source,
    read_plugin_source,
)


VALID_META = b"""
ALGORITHM_META = {
    "short_id": "BytesPlugin",
    "display_name": "Bytes Plugin",
    "category": "Custom",
    "paper_faithful": False,
    "description": "Plugin loaded from bytes.",
    "references": ["-"],
    "params": [],
    "constraint_policy": "deb_prefers",
    "api_version": 1,
}
"""


def test_reads_source_once_and_hashes_exact_bytes(tmp_path):
    path = tmp_path / "algorithm.py"
    path.write_bytes(VALID_META)

    source = read_plugin_source(path)

    assert source.source_bytes == VALID_META
    assert source.source_text == VALID_META.decode("utf-8")
    assert source.sha256 == hashlib.sha256(VALID_META).hexdigest()
    assert source.size_bytes == len(VALID_META)
    assert source.original_path == path.resolve()


def test_accepts_utf8_bom_and_hash_includes_bom(tmp_path):
    original = b"\xef\xbb\xbf" + VALID_META
    path = tmp_path / "bom_plugin.py"
    path.write_bytes(original)

    source = read_plugin_source(path)

    assert source.source_bytes == original
    assert source.source_text == VALID_META.decode("utf-8")
    assert source.sha256 == hashlib.sha256(original).hexdigest()
    assert parse_plugin_metadata_bytes(source.source_bytes)["short_id"] == "BytesPlugin"


@pytest.mark.parametrize("payload", [b"\xff", b"\xfe\xff" + VALID_META, b"\xff\xfe" + VALID_META])
def test_rejects_invalid_or_non_utf8_source(payload):
    with pytest.raises(PluginSourceError, match="UTF-8"):
        decode_plugin_source(payload)


def test_rejects_non_bytes_for_decoder():
    with pytest.raises(TypeError, match="bytes"):
        decode_plugin_source("ALGORITHM_META = {}")  # type: ignore[arg-type]


def test_metadata_parser_accepts_utf8_bytes():
    assert parse_plugin_metadata_bytes(VALID_META)["short_id"] == "BytesPlugin"


def test_metadata_parser_rejects_invalid_utf8_bytes():
    with pytest.raises(PluginSourceError, match="UTF-8"):
        parse_plugin_metadata_bytes(b"ALGORITHM_META = {}\n# \xff")


def test_rejects_source_larger_than_one_mib_before_reading(tmp_path):
    path = tmp_path / "too_large.py"
    path.write_bytes(b"#" + b"x" * MAX_PLUGIN_SOURCE_BYTES)

    with pytest.raises(PluginSourceError, match="exceeds"):
        read_plugin_source(path)


def test_enforces_custom_size_limit_during_acquisition(tmp_path):
    path = tmp_path / "limited.py"
    path.write_bytes(b"12345")

    with pytest.raises(PluginSourceError, match="exceeds"):
        read_plugin_source(path, max_bytes=4)


@pytest.mark.parametrize("filename", ["plugin.txt", "plugin.pyc", "plugin"])
def test_rejects_non_py_extensions(tmp_path, filename):
    path = tmp_path / filename
    path.write_bytes(VALID_META)

    with pytest.raises(PluginSourceError, match=".py"):
        read_plugin_source(path)


def test_rejects_relative_path(tmp_path, monkeypatch):
    path = tmp_path / "plugin.py"
    path.write_bytes(VALID_META)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(PluginSourceError, match="absolute"):
        read_plugin_source(Path("plugin.py"))


def test_rejects_directory_even_with_py_suffix(tmp_path):
    path = tmp_path / "folder.py"
    path.mkdir()

    with pytest.raises(PluginSourceError, match="regular file"):
        read_plugin_source(path)


def test_rejects_symbolic_link_when_supported(tmp_path):
    target = tmp_path / "target.py"
    target.write_bytes(VALID_META)
    link = tmp_path / "link.py"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation is unavailable: {exc}")

    with pytest.raises(PluginSourceError, match="symbolic link|reparse"):
        read_plugin_source(link)


def test_source_bytes_remain_independent_after_original_changes(tmp_path):
    path = tmp_path / "plugin.py"
    path.write_bytes(VALID_META)

    source = read_plugin_source(path)
    path.write_bytes(b"ALGORITHM_META = {'changed': True}\n")

    assert source.source_bytes == VALID_META
    assert source.sha256 == hashlib.sha256(VALID_META).hexdigest()


def test_source_with_valid_utf8_but_invalid_python_is_not_executed(tmp_path):
    path = tmp_path / "invalid.py"
    path.write_bytes(b"ALGORITHM_META = (\n")

    source = read_plugin_source(path)
    with pytest.raises(PluginMetadataError, match="Syntax error"):
        parse_plugin_metadata_bytes(source.source_bytes)
