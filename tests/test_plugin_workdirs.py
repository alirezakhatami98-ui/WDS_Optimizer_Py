import os
import subprocess
import sys
import time

from wds_optimizer.plugin_sandbox import workdirs


def _dead_pid():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _make(root, name, *, age=7200):
    path = root / name
    path.mkdir()
    (path / "scratch.txt").write_text("x")
    stamp = time.time() - age
    os.utime(path, (stamp, stamp))
    return path


def test_sweep_removes_only_old_folders_of_dead_owners(tmp_path):
    dead = _dead_pid()
    stale = _make(tmp_path, f"wds_plugin_p{dead}_abc")
    young = _make(tmp_path, f"wds_plugin_p{dead}_new", age=10)
    live = _make(tmp_path, f"{workdirs.current_prefix()}abc")
    parent = _make(tmp_path, f"wds_plugin_p{os.getppid()}_abc")
    legacy = _make(tmp_path, "wds_plugin_k3j2h1")
    other = _make(tmp_path, "someone_elses_folder")

    assert workdirs.sweep_stale_workdirs(tmp_path) == 1

    assert not stale.exists()
    for kept in (young, live, parent, legacy, other):
        assert kept.exists()


def test_sweep_does_not_follow_links(tmp_path):
    target = _make(tmp_path, "user_data")
    link = tmp_path / f"wds_plugin_p{_dead_pid()}_link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        return  # creating symlinks needs a privilege on Windows
    workdirs.sweep_stale_workdirs(tmp_path, min_age_s=0)
    assert (target / "scratch.txt").exists()
