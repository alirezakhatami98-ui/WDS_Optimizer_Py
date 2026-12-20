"""Parity test with the real hydraulic evaluator (no fake).

The shipped sample plugin is deterministic for a fixed seed, so running
it inside the sandbox must give exactly the same design and score as
running it in-process.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from wds_optimizer.algorithms.config import AlgorithmConfig
from wds_optimizer.api import build_problem
from wds_optimizer.plugin_sandbox import run_plugin_sandboxed

REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "plugins" / "sample_plugin.py"

NETWORK_INP = """\
[TITLE]
sandbox parity test network

[JUNCTIONS]
J1  0  5
J2  0  5
J3  0  5

[RESERVOIRS]
R1  50

[PIPES]
P1  R1  J1  1000  200  100  0  Open
P2  J1  J2   800  200  100  0  Open
P3  J2  J3  1200  200  100  0  Open

[OPTIONS]
 Units      LPS
 Headloss   H-W

[END]
"""


@pytest.fixture
def real_problem(tmp_path):
    (tmp_path / "net.inp").write_text(NETWORK_INP)
    (tmp_path / "D.txt").write_text("150\n200\n250\n")
    (tmp_path / "Cost.txt").write_text("100\n150\n200\n")
    problem, _units, _wn = build_problem(
        inp_path=tmp_path / "net.inp", d_path=tmp_path / "D.txt",
        cost_path=tmp_path / "Cost.txt", diam_unit="mm",
        constraints={
            "Pmin": {"enabled": True, "value": 30.0},
            "Pmax": {"enabled": False, "value": 100.0},
            "Vmin": {"enabled": False, "value": 0.0},
            "Vmax": {"enabled": True, "value": 2.5},
        })
    return problem


def _in_process(problem, config):
    spec = importlib.util.spec_from_file_location("_sample_inproc", SAMPLE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.run(problem, config, meta={})


def test_sample_plugin_sandbox_matches_in_process(real_problem):
    def cfg():
        return AlgorithmConfig(NS=10, MaxGen=5, Seed=7, Cache={})

    s_score, s_pos, s_conv, s_feas = run_plugin_sandboxed(
        SAMPLE, real_problem, cfg(), short_id="MyRandomSearch")
    p_score, p_pos, p_conv, p_feas = _in_process(real_problem, cfg())

    assert s_score == pytest.approx(p_score)
    np.testing.assert_allclose(s_pos, p_pos)
    assert s_feas == p_feas
    np.testing.assert_allclose(s_conv, p_conv)
