
from types import SimpleNamespace

import numpy as np
import pytest
import threading
from pathlib import Path
from wntr.epanet.exceptions import EpanetException

from wds_optimizer.hydraulics.fast_solver import (
    FastEpanetSolver,
    _Project,
)
import wds_optimizer.hydraulics.fast_solver as fast_solver_module


class FakeEN:
    def __init__(self, *, error_code=0, warnings=None, exception=None):
        self.errcode = 0
        self.errcodelist = []
        self.error_code = error_code
        self.warnings_to_add = list(warnings or [])
        self.exception = exception
        self.recovered = False

    def ENsetlinkvalue(self, *args):
        self.errcode = 0

    def ENinitH(self, *args):
        self.errcode = 0

    def ENrunH(self):
        self.errcode = self.error_code
        self.errcodelist.extend(self.warnings_to_add)
        self.warnings_to_add.clear()

        if self.exception is not None:
            raise self.exception

    def ENgetnodevalue(self, *args):
        self.errcode = 0
        return 25.0

    def ENgetlinkvalue(self, *args):
        self.errcode = 0
        return 1.5

    def ENcloseH(self):
        self.errcode = 0

    def ENopenH(self):
        self.errcode = 0
        self.recovered = True


def make_solver(fake_en):
    solver = FastEpanetSolver.__new__(FastEpanetSolver)
    solver._proj = SimpleNamespace(
        en=fake_en,
        lock=__import__("threading").RLock(),
        closed=False,
    )
    solver._link_idx = [1]
    solver._node_idx = [2]
    solver._d_from_m = 1.0
    solver._p_to_m = 1.0
    solver._v_to_ms = 1.0
    solver._q_to_m3_s = 1.0
    return solver


def test_solve_result_returns_successful_hydraulic_result():
    fake = FakeEN(warnings=["EPANET warning 2"])
    solver = make_solver(fake)

    result = solver.solve_result([0.3])

    assert result.converged is True
    np.testing.assert_allclose(result.pressures, [25.0])
    np.testing.assert_allclose(result.velocities, [1.5])
    np.testing.assert_allclose(result.flows, [1.5])
    assert result.warnings == ("EPANET warning 2",)
    assert fake.errcodelist == []


def test_error_1_returns_hydraulic_failure_and_recovers():
    fake = FakeEN(error_code=1)
    solver = make_solver(fake)

    result = solver.solve_result([0.3])

    assert result.converged is False
    assert result.pressures is None
    assert result.velocities is None
    assert result.flows is None
    assert fake.recovered is True


def test_non_finite_fast_flow_marks_result_unconverged():
    class NonFiniteFlowEN(FakeEN):
        def ENgetlinkvalue(self, index, parameter):
            self.errcode = 0
            return float("nan") if parameter == fast_solver_module._EN_FLOW else 1.5

    result = make_solver(NonFiniteFlowEN()).solve_result([0.3])

    assert result.converged is False
    assert result.flows is not None
    assert np.isnan(result.flows).all()


def test_error_110_returns_hydraulic_failure_and_recovers():
    fake = FakeEN(
        error_code=110,
        exception=EpanetException(110),
    )
    solver = make_solver(fake)

    result = solver.solve_result([0.3])

    assert result.converged is False
    assert result.pressures is None
    assert result.velocities is None
    assert fake.recovered is True


@pytest.mark.parametrize("error_code", [101, 999])
def test_unknown_epanet_errors_propagate(error_code):
    fake = FakeEN(
        error_code=error_code,
        exception=EpanetException(error_code),
    )
    solver = make_solver(fake)

    with pytest.raises(EpanetException):
        solver.solve_result([0.3])


def test_warnings_are_cleared_when_unknown_epanet_error_propagates():
    class WarningThenUnknownErrorEN(FakeEN):
        def ENrunH(self):
            if self.exception is not None:
                exception = self.exception
                self.exception = None
                self.errcode = self.error_code
                self.errcodelist.extend(self.warnings_to_add)
                self.warnings_to_add.clear()
                raise exception

            super().ENrunH()

    fake = WarningThenUnknownErrorEN(
        error_code=101,
        warnings=["Warning before unknown error"],
        exception=EpanetException(101),
    )
    solver = make_solver(fake)

    with pytest.raises(EpanetException):
        solver.solve_result([0.3])

    assert fake.errcodelist == []

    result = solver.solve_result([0.3])

    assert result.converged is True
    assert result.warnings == ()
    assert fake.errcodelist == []


def test_legacy_solve_returns_three_item_tuple():
    fake = FakeEN()
    solver = make_solver(fake)

    result = solver.solve([0.3])

    assert isinstance(result, tuple)
    assert len(result) == 3
    assert result[2] is True


def test_warnings_do_not_leak_between_evaluations():
    fake = FakeEN(warnings=["First warning"])
    solver = make_solver(fake)

    first = solver.solve_result([0.3])
    second = solver.solve_result([0.3])

    assert first.warnings == ("First warning",)
    assert second.warnings == ()


@pytest.mark.parametrize(
    "failure_method",
    ["ENopenH", "ENgetlinkindex"],
)
def test_constructor_failure_closes_epanet_and_removes_tempdir(
    monkeypatch, tmp_path, failure_method
):
    calls = []

    class FakeEN:
        errcodelist = []

        def ENopen(self, *args):
            calls.append("ENopen")
            self.tmpdir = Path(args[1]).parent

        def ENopenH(self):
            calls.append("ENopenH")
            if failure_method == "ENopenH":
                raise RuntimeError("original initialization error")

        def ENgetlinkindex(self, name):
            calls.append("ENgetlinkindex")
            if failure_method == "ENgetlinkindex":
                raise RuntimeError("original initialization error")
            return 1

        def ENgetnodeindex(self, name):
            calls.append("ENgetnodeindex")
            return 2

        def ENcloseH(self):
            calls.append("ENcloseH")

        def ENclose(self):
            calls.append("ENclose")

    fake = FakeEN()

    monkeypatch.setattr(
        fast_solver_module.tempfile,
        "mkdtemp",
        lambda **kwargs: str(tmp_path / "wds_epanet_test"),
    )
    (tmp_path / "wds_epanet_test").mkdir()

    monkeypatch.setattr(
        fast_solver_module.wntr.network,
        "write_inpfile",
        lambda wn, path: Path(path).write_text("fake inp"),
    )
    monkeypatch.setattr(
        fast_solver_module,
        "ENepanet",
        lambda: fake,
    )

    wn = SimpleNamespace(
        options=SimpleNamespace(
            hydraulic=SimpleNamespace(inpfile_units="LPS")
        )
    )

    with pytest.raises(
        RuntimeError,
        match="original initialization error",
    ):
        FastEpanetSolver(wn, ["P1"], ["J1"])

    assert calls[-2:] == ["ENcloseH", "ENclose"]
    assert not (tmp_path / "wds_epanet_test").exists()


def test_constructor_cleanup_errors_do_not_mask_original_error(
    monkeypatch, tmp_path
):
    calls = []

    class FakeEN:
        errcodelist = []

        def ENopen(self, *args):
            calls.append("ENopen")

        def ENopenH(self):
            raise RuntimeError("original initialization error")

        def ENcloseH(self):
            calls.append("ENcloseH")
            raise RuntimeError("cleanup error")

        def ENclose(self):
            calls.append("ENclose")

    fake = FakeEN()
    temp_dir = tmp_path / "wds_epanet_test"
    temp_dir.mkdir()

    monkeypatch.setattr(
        fast_solver_module.tempfile,
        "mkdtemp",
        lambda **kwargs: str(temp_dir),
    )
    monkeypatch.setattr(
        fast_solver_module.wntr.network,
        "write_inpfile",
        lambda wn, path: Path(path).write_text("fake inp"),
    )
    monkeypatch.setattr(
        fast_solver_module,
        "ENepanet",
        lambda: fake,
    )

    wn = SimpleNamespace(
        options=SimpleNamespace(
            hydraulic=SimpleNamespace(inpfile_units="LPS")
        )
    )

    with pytest.raises(
        RuntimeError,
        match="original initialization error",
    ):
        FastEpanetSolver(wn, ["P1"], ["J1"])

    assert calls == ["ENopen", "ENcloseH", "ENclose"]
    assert not temp_dir.exists()


def test_project_close_is_idempotent(tmp_path):
    calls = []

    class FakeEN:
        def ENcloseH(self):
            calls.append("ENcloseH")

        def ENclose(self):
            calls.append("ENclose")

    temp_dir = tmp_path / "epanet_project"
    temp_dir.mkdir()

    project = _Project(FakeEN(), str(temp_dir))

    project.close()
    project.close()

    assert calls == ["ENcloseH", "ENclose"]
    assert project.closed is True
    assert not temp_dir.exists()


def test_project_close_continues_after_encloseh_failure(tmp_path):
    calls = []

    class FakeEN:
        def ENcloseH(self):
            calls.append("ENcloseH")
            raise RuntimeError("hydraulic cleanup failed")

        def ENclose(self):
            calls.append("ENclose")

    temp_dir = tmp_path / "epanet_project"
    temp_dir.mkdir()

    project = _Project(FakeEN(), str(temp_dir))

    project.close()

    assert calls == ["ENcloseH", "ENclose"]
    assert project.closed is True
    assert not temp_dir.exists()

    # A second close must not retry either operation.
    project.close()
    assert calls == ["ENcloseH", "ENclose"]


@pytest.mark.parametrize(
    "failure_stage",
    ["ENsetlinkvalue", "ENinitH", "ENrunH"],
)
def test_error_1_is_detected_at_every_hydraulic_stage(failure_stage):
    class StageFailureEN(FakeEN):
        def ENsetlinkvalue(self, *args):
            self.errcode = 1 if failure_stage == "ENsetlinkvalue" else 0

        def ENinitH(self, *args):
            self.errcode = 1 if failure_stage == "ENinitH" else 0

        def ENrunH(self):
            self.errcode = 1 if failure_stage == "ENrunH" else 0

    fake = StageFailureEN()
    solver = make_solver(fake)

    result = solver.solve_result([0.3])

    assert result.converged is False
    assert result.pressures is None
    assert result.velocities is None
    assert fake.recovered is True


def test_unexpected_error_while_reading_results_propagates():
    class ReadFailureEN(FakeEN):
        def ENgetnodevalue(self, *args):
            self.errcode = 1
            raise EpanetException(1)

    fake = ReadFailureEN()
    solver = make_solver(fake)

    with pytest.raises(EpanetException):
        solver.solve_result([0.3])


def test_recovery_warnings_are_preserved_without_leaking():
    class RecoveryWarningEN(FakeEN):
        def ENopenH(self):
            self.errcode = 0
            self.errcodelist.append("Recovery warning")
            self.recovered = True

    fake = RecoveryWarningEN(
        error_code=110,
        exception=EpanetException(110),
    )
    solver = make_solver(fake)

    result = solver.solve_result([0.3])

    assert result.converged is False
    assert result.warnings == ("Recovery warning",)
    assert fake.errcodelist == []


def test_validation_cleanup_error_does_not_mask_original_error(
    monkeypatch,
):
    calls = []

    class FakeSolver:
        def close(self):
            calls.append("close")
            raise RuntimeError("cleanup failed")

    solver = FakeSolver()

    def fake_reference(*args):
        raise ValueError("original validation error")

    monkeypatch.setattr(
        fast_solver_module,
        "FastEpanetSolver",
        lambda *args: solver,
    )
    monkeypatch.setattr(
        fast_solver_module,
        "_run_hydraulic_simulation_result",
        fake_reference,
    )

    problem = {
        "wn": object(),
        "pipe_names": ["P1"],
        "junction_names": ["J1"],
        "InitialD": np.array([100.0]),
        "VariablePipes": np.array([0]),
        "D": np.array([100.0, 200.0]),
    }

    with pytest.raises(
        ValueError,
        match="original validation error",
    ):
        fast_solver_module._validated_solver(problem)

    assert calls == ["close"]