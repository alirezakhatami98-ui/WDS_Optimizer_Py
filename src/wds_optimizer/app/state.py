"""Session-state management for the Streamlit app."""

import streamlit as st


_KEYS = {
    "inp_path": None, "d_path": None, "cost_path": None,
    "diam_unit": "in",
    "ns": 50, "max_gen": 500,
    "pmin": 30.0, "pmax": 100.0, "vmin": 0.0, "vmax": 2.5,
    "use_pmin": True, "use_pmax": False,
    "use_vmin": False, "use_vmax": True,
    "fixed_pipes": "",
    "ga_pc": 0.8, "ga_pm": 0.03, "ga_sel": "tournament",
    "pso_w": 0.7, "pso_c1": 1.5, "pso_c2": 1.5,
    "de_f": 0.5, "de_cr": 0.3, "de_strategy": "rand/1/bin",
    "sade_fmin": 0.1, "sade_fmax": 0.9, "sade_crmin": 0.1, "sade_crmax": 0.9,
    "sade_conv": True, "sade_tol": 1e-6, "sade_stag": 300,
    "constraint_policy": "deb_prefers",
    "n_runs": 3, "exp_seed": 1,
    "only_feasible": False,
    "experiment": None,
    "best_algo": None, "best_run_index": None,
    "best_position_m": None, "best_score": None, "best_feasible": False,
    "node_pressures": None, "pipe_velocities": None,
    "hydraulics_converged": False,
    "problem_snapshot": None,
    # Sensitivity analysis (v0.8.2)
    "sensitivity_dialog_open": False,
    "sensitivity_plan": None,        # lazy init on first dialog open
    "sensitivity_algos": None,       # lazy init
    "sensitivity_runs": 3,
    "sensitivity_batches": [],       # list of {batch, benchmark_name,
                                     #          timestamp, algos, runs,
                                     #          cancelled}
    "compare_result": None,
    "report_zip":      None,
    "report_filename": None,
    "history": [],                # list of HistoryEntry
    "run_name_input": "",         # optional name before Run
    "history_rename_id": None,    # entry_id being renamed
    "history_delete_id": None,    # entry_id pending delete
    "_clear_run_name": False,     # sentinel: clear run_name_input next run
    "_plugins_discovered": False,    # manifest restoration runs once per session
    "_plugins_report": None,         # status report from manifest restoration
    "_plugins_security_ack": False,  # user acknowledged plugin inspection warning
    "_plugins_error": None,          # registry restoration diagnostic
    "_plugin_candidate_path": "",    # original path selected in Algorithm Manager
    "_plugin_clear_candidate": False, # clear path before next widget creation
    "_plugin_clear_remove_confirmation": None, # clear stale confirmation state
    "network_units":      None,   # dict from detect_network_units
    "network_units_prev": None,   # previous units (for auto-convert on switch)
    "job":        None,           # BackgroundJob currently running (or None)
    "job_notice": None,           # (level, message, details) shown once
}


def init_state():
    for key, default in _KEYS.items():
        if key not in st.session_state:
            st.session_state[key] = default


def reset_experiment():
    for key in (
        "experiment", "best_algo", "best_run_index",
        "best_position_m", "best_score", "best_feasible",
        "node_pressures", "pipe_velocities",
        "hydraulics_converged", "problem_snapshot", "sweep_result",
        "report_zip", "report_filename",
    ):
        st.session_state[key] = _KEYS[key]