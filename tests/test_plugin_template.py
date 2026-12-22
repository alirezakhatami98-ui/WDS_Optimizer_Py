"""The downloadable starter template must conform to API v2."""
from __future__ import annotations

import ast
from pathlib import Path

from wds_optimizer.algorithm_api.metadata import validate_algorithm_metadata


def test_downloadable_template_metadata_is_valid_api_v2():
    source = (
        Path(__file__).resolve().parents[1]
        / "src" / "wds_optimizer" / "plugin_api_v2_template.py"
    )
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))

    assignment = next(
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name)
            and target.id == "ALGORITHM_META"
            for target in node.targets
        )
    )
    metadata = ast.literal_eval(assignment.value)
    normalized = validate_algorithm_metadata(metadata)

    assert normalized["api_version"] == 2
    assert normalized["short_id"] == "MY_ALGORITHM"


def test_downloadable_template_exposes_api_v2_run_signature():
    source = (
        Path(__file__).resolve().parents[1]
        / "src" / "wds_optimizer" / "plugin_api_v2_template.py"
    )
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    run = next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "run"
    )
    assert [arg.arg for arg in run.args.args] == ["problem", "config"]
    assert [arg.arg for arg in run.args.kwonlyargs] == ["evaluator", "context"]
