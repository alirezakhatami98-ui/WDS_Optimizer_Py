from __future__ import annotations

import os
import sys

import pytest

from wds_optimizer.algorithm_api.sandbox.windows_probe import (
    run_native_appcontainer_access_probe,
)


@pytest.mark.skipif(
    sys.platform != "win32"
    or os.environ.get("WDS_RUN_WINDOWS_APPCONTAINER_PROBE_TESTS") != "1",
    reason=(
        "Opt-in native AppContainer effective-access test; set "
        "WDS_RUN_WINDOWS_APPCONTAINER_PROBE_TESTS=1"
    ),
)
def test_native_appcontainer_effective_access_matrix(tmp_path):
    result = run_native_appcontainer_access_probe(tmp_path)

    assert result["token_is_appcontainer"] is True
    assert result["token_sid_matches"] is True
    assert result["own_workspace"] is True
    for key in (
        "protected_read",
        "protected_write",
        "other_workspace",
        "runtime_write",
    ):
        assert result[key] == {"denied": True, "error": 5}
