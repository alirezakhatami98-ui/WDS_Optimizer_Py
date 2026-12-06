"""Tests for non-executing legacy plugin metadata parsing."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer.algorithm_api.plugin_metadata import (
    PluginMetadataError,
    UnsupportedPluginAPIVersion,
    parse_plugin_metadata,
)


VALID_META = {
    "short_id": "TestAlgo",
    "display_name": "Test Algorithm",
    "category": "Custom",
    "paper_faithful": False,
    "description": "A test plugin.",
    "references": ["-"],
    "params": [
        {
            "key": "my_p",
            "name": "p",
            "display_name": "P",
            "type": "float",
            "default": 0.5,
            "min": 0.0,
            "max": 1.0,
            "maps_to": None,
            "description": "test param",
        }
    ],
    "constraint_policy": "deb_prefers",
    "api_version": 1,
}


def _source(meta: str | None = None, extra: str = "") -> str:
    literal = repr(VALID_META) if meta is None else meta
    return f"ALGORITHM_META = {literal}\n{extra}"


def test_parses_existing_sample_plugin_metadata():
    sample = (
        Path(__file__).resolve().parents[1]
        / "plugins"
        / "sample_plugin.py"
    )
    parsed = parse_plugin_metadata(
        sample.read_text(encoding="utf-8"),
        filename=str(sample),
    )
    assert parsed["short_id"] == "MyRandomSearch"
    assert parsed["api_version"] == 1
    assert parsed["params"][0]["maps_to"] is None


def test_accepts_multiline_literal_with_comments_and_parentheses():
    source = textwrap.dedent(
        """
        ALGORITHM_META = (
            {  # static plugin metadata
                "short_id": "TestAlgo",
                "display_name": "Test Algorithm",
                "category": "Custom",
                "paper_faithful": False,
                "description": (
                    "A multiline "
                    "description."
                ),
                "references": ["-"],
                "params": [],
                "constraint_policy": "deb_prefers",
                "api_version": 1,
            }
        )
        """
    )
    assert parse_plugin_metadata(source)["short_id"] == "TestAlgo"


def test_rejects_python_syntax_error():
    with pytest.raises(PluginMetadataError, match="Syntax error"):
        parse_plugin_metadata("ALGORITHM_META = {\n")


def test_rejects_dynamic_metadata_without_evaluating_it(tmp_path):
    marker = tmp_path / "must_not_exist.txt"
    source = (
        "ALGORITHM_META = create_metadata()\n"
        f"open({str(marker)!r}, 'w').write('executed')\n"
    )
    with pytest.raises(PluginMetadataError, match="literal"):
        parse_plugin_metadata(source)
    assert not marker.exists()


def test_rejects_missing_metadata():
    with pytest.raises(PluginMetadataError, match="missing ALGORITHM_META"):
        parse_plugin_metadata("def run():\n    return None\n")


@pytest.mark.parametrize(
    "source",
    [
        _source() + "\nALGORITHM_META = " + repr(VALID_META),
        _source(extra="ALGORITHM_META = " + repr(VALID_META)),
    ],
)
def test_rejects_multiple_metadata_bindings(source):
    with pytest.raises(PluginMetadataError, match="declared exactly once"):
        parse_plugin_metadata(source)


@pytest.mark.parametrize(
    "source",
    [
        "if True:\n    ALGORITHM_META = " + repr(VALID_META),
        "def make():\n    ALGORITHM_META = " + repr(VALID_META),
        "class Holder:\n    ALGORITHM_META = " + repr(VALID_META),
    ],
)
def test_rejects_nested_metadata_declaration(source):
    with pytest.raises(PluginMetadataError, match="module-level"):
        parse_plugin_metadata(source)


@pytest.mark.parametrize(
    "source",
    [
        "ALGORITHM_META: dict = " + repr(VALID_META),
        "ALGORITHM_META = OTHER = " + repr(VALID_META),
    ],
)
def test_rejects_annotated_and_chained_assignment(source):
    with pytest.raises(PluginMetadataError, match="module-level"):
        parse_plugin_metadata(source)


def test_rejects_invalid_legacy_metadata():
    bad = dict(VALID_META)
    bad["params"] = [
        {
            "key": "bad",
            "name": "bad",
            "display_name": "Bad",
            "type": "float",
            "default": 0.5,
            "description": "bad",
            "maps_to": ("GA", "Pc"),
        }
    ]
    with pytest.raises(PluginMetadataError, match="maps_to"):
        parse_plugin_metadata(_source(repr(bad)))


def test_unsupported_api_version_is_distinguished_as_skipped_case():
    bad = dict(VALID_META)
    bad["api_version"] = 99
    with pytest.raises(UnsupportedPluginAPIVersion, match="api_version=99"):
        parse_plugin_metadata(_source(repr(bad)))


def test_parser_does_not_import_plugin_or_register_callable(tmp_path):
    module_name = "_test_nonexecuted_plugin_module"
    marker = tmp_path / "imported.txt"
    source = (
        _source()
        + f"\nopen({str(marker)!r}, 'w').write('executed')\n"
        + "\ndef run(problem, config, **kwargs):\n    return None\n"
    )

    assert module_name not in sys.modules
    before_registry = set(ALGORITHM_REGISTRY)
    metadata = parse_plugin_metadata(source, filename=module_name)

    assert metadata["short_id"] == "TestAlgo"
    assert not marker.exists()
    assert module_name not in sys.modules
    assert set(ALGORITHM_REGISTRY) == before_registry
