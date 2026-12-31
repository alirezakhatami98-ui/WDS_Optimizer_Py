import pytest


@pytest.fixture(autouse=True)
def _isolated_user_data_dir(tmp_path_factory, monkeypatch):
    """Keep plugin registration and consent records out of the real profile.

    Loading a plugin in a test requires approving it, which writes a consent
    record. It must never land in the developer's ``~/.wds_optimizer``.
    """
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR",
                       str(tmp_path_factory.mktemp("wds-user-data")))
