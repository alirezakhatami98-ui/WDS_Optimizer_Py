from __future__ import annotations
import json
from pathlib import Path
import pytest
from wds_optimizer.algorithm_api.sandbox.config import SandboxLimits
from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError
from wds_optimizer.algorithm_api.sandbox import worker_bundle

def _make_bundle(root: Path) -> Path:
    python_root = root / "worker-python"
    runtime_root = root / "worker-runtime"
    python_root.mkdir(parents=True)
    runtime_root.mkdir()
    for name in ("python.exe", "python313.dll", "python3.dll", "python313.zip"):
        (python_root / name).write_bytes(b"fixed-test-placeholder")
    (python_root / "python313._pth").write_text(
        "python313.zip\n.\n\n# import site\n", encoding="utf-8"
    )
    (runtime_root / "worker_bootstrap.py").write_text(
        "raise SystemExit(0)\n", encoding="utf-8"
    )
    manifest = {
        "format": "wds-worker-runtime-manifest",
        "format_version": 1,
        "api_version": 2,
        "python": {
            "minimum": "3.11",
            "maximum_exclusive": "3.14",
            "target": "3.13",
            "implementation": "CPython",
            "platform": "win_amd64",
        },
        "numpy": {"required": True, "bundled": True, "version": "2.2.6"},
        "plugin_execution_enabled": False,
    }
    (runtime_root / "worker-runtime-manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    return root

def _limits():
    return SandboxLimits(
        wall_clock_timeout_seconds=30, cpu_time_seconds=20,
        cpu_quota_us=50000, cpu_period_us=100000,
        memory_bytes=256 * 1024 * 1024, max_processes=1,
        max_frame_bytes=1024 * 1024, max_stderr_bytes=64 * 1024,
        workspace_bytes=16 * 1024 * 1024,
    )

def test_resolver_accepts_only_the_pinned_bundle_layout(tmp_path):
    bundle = worker_bundle.resolve_worker_runtime_bundle(_make_bundle(tmp_path / "bundle"))
    assert bundle.interpreter == (tmp_path / "bundle" / "worker-python" / "python.exe").resolve()
    assert bundle.bootstrap == (tmp_path / "bundle" / "worker-runtime" / "worker_bootstrap.py").resolve()

@pytest.mark.parametrize(
    "mutation",
    [
        "plugin_enabled", "wrong_python", "wrong_numpy",
        "extra_pth_path", "duplicate_manifest_key",
    ],
)
def test_resolver_rejects_policy_or_runtime_mismatch(tmp_path, mutation):
    root = _make_bundle(tmp_path / "bundle")
    manifest_path = root / "worker-runtime" / "worker-runtime-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if mutation == "plugin_enabled":
        manifest["plugin_execution_enabled"] = True
    elif mutation == "wrong_python":
        manifest["python"]["target"] = "3.12"
    elif mutation == "wrong_numpy":
        manifest["numpy"]["version"] = "2.2.5"
    elif mutation == "extra_pth_path":
        (root / "worker-python" / "python313._pth").write_text(
            "python313.zip\n.\nC:\\unexpected\n", encoding="utf-8"
        )
    if mutation == "duplicate_manifest_key":
        manifest_path.write_text(
            '{"format":"wds-worker-runtime-manifest","format":"bad"}',
            encoding="utf-8",
        )
    else:
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SandboxSetupError):
        worker_bundle.resolve_worker_runtime_bundle(root)

def test_resolver_rejects_missing_runtime_file(tmp_path):
    root = _make_bundle(tmp_path / "bundle")
    (root / "worker-python" / "python3.dll").unlink()
    with pytest.raises(SandboxSetupError, match="python3.dll"):
        worker_bundle.resolve_worker_runtime_bundle(root)

def test_suspended_bundle_launcher_passes_only_fixed_bootstrap_and_never_resumes(
    tmp_path, monkeypatch
):
    root = _make_bundle(tmp_path / "bundle")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    profile = object()
    captured = {}
    def fake_create(config, supplied_profile, *, arguments, _api):
        captured.update(config=config, profile=supplied_profile, arguments=arguments, api=_api)
        return object()
    monkeypatch.setattr(worker_bundle, "create_suspended_windows_worker", fake_create)
    worker_bundle.create_suspended_packaged_worker(
        root, workspace_root=workspace, profile=profile, limits=_limits(), _api="test-api",
    )
    assert captured["profile"] is profile
    assert captured["config"].worker_entrypoint == (root / "worker-python" / "python.exe").resolve()
    assert captured["config"].runtime_paths == (
        (root / "worker-python").resolve(), (root / "worker-runtime").resolve(),
    )
    assert captured["arguments"] == (
        str((root / "worker-runtime" / "worker_bootstrap.py").resolve()), "--self-check",
    )
    assert captured["api"] == "test-api"

def test_launcher_rejects_relative_workspace_before_process_creation(tmp_path, monkeypatch):
    root = _make_bundle(tmp_path / "bundle")
    called = False
    def fake_create(*args, **kwargs):
        nonlocal called
        called = True
    monkeypatch.setattr(worker_bundle, "create_suspended_windows_worker", fake_create)
    with pytest.raises(ValueError, match="absolute path"):
        worker_bundle.create_suspended_packaged_worker(
            root, workspace_root=Path("relative-workspace"),
            profile=object(), limits=_limits(),
        )
    assert called is False
