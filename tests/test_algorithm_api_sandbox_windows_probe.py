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

    # The native opt-in probe is the only source of these host-specific facts.
    # Emit only the quota-feasibility identity/capability observations so the
    # developer can report them without dumping unrelated probe details.
    print("P2.26a native quota identity observations:")
    for key in (
        "token_user_sid",
        "token_owner_sid",
        "token_appcontainer_sid",
        "created_file_owner_sid",
        "created_file_owner_matches_token_owner",
        "created_file_owner_matches_token_user",
        "created_file_owner_matches_appcontainer_sid",
        "volume_quota_capability",
    ):
        print(f"{key}={result[key]!r}")

    assert result["token_is_appcontainer"] is True
    assert result["token_sid_matches"] is True
    assert result["own_workspace"] is True

    assert result["token_user_sid"].startswith("S-1-")
    assert result["token_owner_sid"].startswith("S-1-")
    assert result["token_appcontainer_sid"].startswith("S-1-")
    assert result["created_file_owner_sid"].startswith("S-1-")
    assert result["created_file_owner_matches_token_owner"] is True
    assert isinstance(result["created_file_owner_matches_token_user"], bool)
    assert isinstance(result["created_file_owner_matches_appcontainer_sid"], bool)

    volume = result["volume_quota_capability"]
    assert volume["filesystem"]
    assert volume["volume_root"]
    assert isinstance(volume["supports_quotas"], bool)
    assert isinstance(volume["filesystem_flags"], int)
    # This first slice intentionally does not query quota state or alter entries.
    assert result["quota_state"] == "not_queried"
    assert result["quota_entries"] == "not_queried"

    for key in (
        "protected_read",
        "protected_write",
        "other_workspace",
        "runtime_write",
    ):
        assert result[key] == {"denied": True, "error": 5}
