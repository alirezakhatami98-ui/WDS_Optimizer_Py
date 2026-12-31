"""M12 D4: inspection runs no plugin code without separate consent."""
import textwrap

import pytest

from wds_optimizer import plugins
from wds_optimizer.plugin_sandbox.static_inspect import static_inspect

META = ('{"short_id": "PROBE", "display_name": "PROBE", "category": "Custom",'
        ' "description": "d", "references": ["-"], "params": [],'
        ' "paper_faithful": False, "constraint_policy": "deb_prefers",'
        ' "api_version": %d}')
RUN = {
    1: "def run(problem, config, *, progress_callback=None,"
       " cancel_callback=None, meta=None):\n    pass\n",
    2: "def run(problem, config, *, evaluator, context):\n    pass\n",
}


@pytest.fixture(autouse=True)
def clean_registry():
    plugins._reset_for_tests()
    yield
    plugins._reset_for_tests()


@pytest.fixture
def no_worker(monkeypatch):
    def refuse(*_a, **_k):
        pytest.fail("the Worker must not run plugin code")

    monkeypatch.setattr(plugins, "inspect_plugin", refuse)
    monkeypatch.setattr(plugins, "inspect_sandboxed_api_v2_plugin", refuse)


def write(tmp_path, body):
    path = tmp_path / "p.py"
    path.write_text(body, encoding="utf-8")
    return path


@pytest.mark.parametrize("version", [1, 2])
def test_literal_metadata_is_read_without_execution(
        tmp_path, no_worker, version):
    path = write(tmp_path, "raise SystemExit('ran')\n"
                 f"ALGORITHM_META = {META % version}\n" + RUN[version])
    result = plugins.register_plugin(path)
    assert result.status == "pending"
    assert result.short_id == "PROBE"
    assert not plugins.is_plugin_trusted(path)


@pytest.mark.parametrize("body", [
    "ALGORITHM_META = dict(short_id='PROBE')\n" + RUN[1],
    f"ALGORITHM_META = {META % 1}\nALGORITHM_META['short_id'] = 'X'\n" + RUN[1],
    f"ALGORITHM_META = {META % 1}\nfrom os import *\n" + RUN[1],
    f"ALGORITHM_META = {META % 1}\n" + RUN[1] + "run = None\n",
    f"ALGORITHM_META = {META % 1}\n@staticmethod\n" + RUN[1],
    f"ALGORITHM_META = {META % 1}\nif True:\n    def run():\n        pass\n"
    + RUN[1],
    f"ALGORITHM_META = {META % 1}\nglobals()['ALGORITHM_META'] = {{}}\n" + RUN[1],
])
def test_dynamic_metadata_needs_consent_and_runs_nothing(
        tmp_path, no_worker, body):
    path = write(tmp_path, body)
    result = plugins.register_plugin(path)
    assert result.status == "needs_inspection_consent"
    assert plugins.list_registered_plugins() == []


def test_consented_inspection_does_not_grant_execution_trust(tmp_path):
    path = write(tmp_path, f"ALGORITHM_META = dict({META % 1})\n" + RUN[1])
    result = plugins.register_plugin(path, allow_inspection_execution=True)
    assert result.status == "pending", result.error
    assert not plugins.is_plugin_trusted(path)


def test_non_plugin_file_is_rejected_without_execution(tmp_path, no_worker):
    result = plugins.inspect_plugin_file(write(tmp_path, "import os\n"))
    assert result.status == "failed"
    assert "ALGORITHM_META" in result.error


def test_static_signature_matches_the_worker(tmp_path):
    source = (f"ALGORITHM_META = {META % 1}\n"
              "def run(a, /, b, *c, d, **e):\n    pass\n")
    path = write(tmp_path, textwrap.dedent(source))
    static = static_inspect(path.read_bytes())
    worker = plugins.inspect_plugin(path)
    assert static["run_info"] == worker["run_info"]
    assert static["meta"] == worker["meta"]


def test_module_cannot_load_under_another_id_after_approval(tmp_path):
    body = (f"ALGORITHM_META = {META % 1}\n" + RUN[1]
            + "def _rename():\n    pass\n")
    # Dynamic rename that the static reader cannot see.
    body += "vars()['ALGORITHM' + '_META']['short_id'] = 'Impostor'\n"
    path = write(tmp_path, body)
    assert plugins.register_plugin(path).short_id == "PROBE"
    result = plugins.approve_registered_plugin(path)
    assert result.status == "failed"
    assert "Impostor" in result.error
    assert "Impostor" not in plugins.get_plugin_short_ids()
