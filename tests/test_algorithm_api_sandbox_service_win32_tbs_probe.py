from __future__ import annotations

import os
import sys

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_tbs_probe import (
    TBS_SUCCESS,
    TPM_VERSION_12,
    TPM_VERSION_20,
    TbsProbeResult,
    WindowsTbsProbeApi,
    probe_tpm20_tbs,
)


class FakeTbs:
    def __init__(
        self,
        *,
        device_result=TBS_SUCCESS,
        tpm_version=TPM_VERSION_20,
        context_result=TBS_SUCCESS,
        handle=0x1234,
        close_result=TBS_SUCCESS,
        device_exception=False,
        context_exception=False,
        close_exception=False,
    ):
        self.device_result = device_result
        self.tpm_version = tpm_version
        self.context_result = context_result
        self.handle = handle
        self.close_result = close_result
        self.device_exception = device_exception
        self.context_exception = context_exception
        self.close_exception = close_exception
        self.calls = []

    def get_device_info(self):
        self.calls.append("device_info")
        if self.device_exception:
            raise OSError("injected")
        return self.device_result, self.tpm_version

    def create_tpm20_context(self):
        self.calls.append("context_create")
        if self.context_exception:
            raise OSError("injected")
        return self.context_result, self.handle

    def close_context(self, handle):
        self.calls.append(("context_close", handle))
        if self.close_exception:
            raise OSError("injected")
        return self.close_result


def test_tpm20_metadata_and_context_success_is_bounded_and_closed():
    api = FakeTbs()
    result = probe_tpm20_tbs(api)
    assert result == TbsProbeResult(
        status="TBS_TPM20_CONTEXT_AVAILABLE",
        tpm_version=TPM_VERSION_20,
        context_created=True,
        device_info_result=TBS_SUCCESS,
        context_create_result=TBS_SUCCESS,
        context_close_result=TBS_SUCCESS,
        reason="metadata_and_context_probe_succeeded",
    )
    assert api.calls == [
        "device_info",
        "context_create",
        ("context_close", 0x1234),
    ]


def test_device_info_failure_fails_closed_without_context_creation():
    api = FakeTbs(device_result=0x8028400F)
    result = probe_tpm20_tbs(api)
    assert result.status == "UNAVAILABLE"
    assert result.reason == "device_info_unavailable"
    assert result.context_created is False
    assert api.calls == ["device_info"]


def test_device_info_exception_fails_closed():
    api = FakeTbs(device_exception=True)
    result = probe_tpm20_tbs(api)
    assert result.status == "UNAVAILABLE"
    assert result.reason == "device_info_call_failed"
    assert api.calls == ["device_info"]


@pytest.mark.parametrize("version", [TPM_VERSION_12, 0, 3])
def test_non_tpm20_version_does_not_create_context(version):
    api = FakeTbs(tpm_version=version)
    result = probe_tpm20_tbs(api)
    assert result.status == "UNAVAILABLE"
    assert result.reason == "tpm20_not_reported"
    assert api.calls == ["device_info"]


def test_malformed_tpm_version_fails_closed():
    api = FakeTbs(tpm_version=True)
    result = probe_tpm20_tbs(api)
    assert result.status == "UNAVAILABLE"
    assert result.reason == "malformed_device_info"
    assert api.calls == ["device_info"]


def test_context_creation_failure_does_not_attempt_close():
    api = FakeTbs(context_result=0x80284010, handle=0)
    result = probe_tpm20_tbs(api)
    assert result.status == "UNAVAILABLE"
    assert result.reason == "context_create_rejected"
    assert api.calls == ["device_info", "context_create"]


def test_context_creation_exception_fails_closed():
    api = FakeTbs(context_exception=True)
    result = probe_tpm20_tbs(api)
    assert result.status == "UNAVAILABLE"
    assert result.reason == "context_create_call_failed"
    assert api.calls == ["device_info", "context_create"]


def test_success_without_context_handle_fails_closed():
    api = FakeTbs(handle=0)
    result = probe_tpm20_tbs(api)
    assert result.status == "UNAVAILABLE"
    assert result.reason == "context_handle_missing"
    assert api.calls == ["device_info", "context_create"]


def test_context_close_failure_invalidates_probe_result():
    api = FakeTbs(close_result=0x80284004)
    result = probe_tpm20_tbs(api)
    assert result.status == "UNAVAILABLE"
    assert result.reason == "context_close_rejected"
    assert result.context_created is True
    assert api.calls[-1] == ("context_close", 0x1234)


def test_context_close_exception_invalidates_probe_result():
    api = FakeTbs(close_exception=True)
    result = probe_tpm20_tbs(api)
    assert result.status == "UNAVAILABLE"
    assert result.reason == "context_close_call_failed"
    assert result.context_created is True


def test_invalid_tbs_result_is_not_accepted():
    api = FakeTbs(device_result=True)
    result = probe_tpm20_tbs(api)
    assert result.status == "UNAVAILABLE"
    assert result.reason == "device_info_call_failed"


def test_windows_adapter_is_not_constructed_off_windows():
    if os.name == "nt":
        pytest.skip("non-Windows constructor guard")
    with pytest.raises(OSError, match="only on Windows"):
        WindowsTbsProbeApi()


@pytest.mark.skipif(sys.platform != "win32", reason="native Windows TBS probe")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_TBS_READ_ONLY_PROBE") != "1",
    reason="Opt-in native read-only TPM 2.0/TBS metadata and context probe",
)
def test_native_tbs_tpm20_metadata_and_context_probe():
    """No TPM command is submitted; no NV or TPM state is read or modified."""
    result = probe_tpm20_tbs(WindowsTbsProbeApi())
    assert result.status in {"TBS_TPM20_CONTEXT_AVAILABLE", "UNAVAILABLE"}
    assert result.tpm_version is None or result.tpm_version in {
        TPM_VERSION_12, TPM_VERSION_20
    }
    assert result.context_created is (result.context_close_result is not None)
