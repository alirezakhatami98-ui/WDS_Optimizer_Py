import pytest


@pytest.fixture(autouse=True)
def _plugin_sandbox_off_by_default(monkeypatch):
    """The sandbox is on by default; most tests load plugins in-process.

    Tests that exercise the sandbox switch it on explicitly with
    ``monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")``.
    """
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "0")
