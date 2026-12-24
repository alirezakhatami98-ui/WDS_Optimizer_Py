# Desktop Python Runtime Packaging (M4)

## Scope

M4 packages the existing Python desktop adapter as a Windows x64 PyInstaller
onedir sidecar and embeds that directory in the Tauri NSIS installer. The
scientific implementation remains in Python. The Tauri process launches the
sidecar over the existing versioned JSON-lines protocol.

The legacy WDS_Optimizer.spec and Streamlit launcher are intentionally
unchanged.

## Runtime layout

The PyInstaller output is:

    desktop/python-runtime/dist/wds-python-runtime/
      wds-python-runtime.exe
      _internal/
        python runtime and packages
        wds_optimizer/
          plugin_sandbox/worker_main.py
        wntr/
          epanet/
            libepanet/
              windows-x64/
                epanet22.dll

PyInstaller's _internal directory is the runtime extraction root exposed
through sys._MEIPASS. The plugin worker script is explicitly copied as a
data file to preserve the path expected by plugin_sandbox.host._default_command().
The same executable dispatches --desktop-adapter and --plugin-worker <script>.

WNTR package data and native libraries are collected without flattening
their package-relative paths. In particular, the EPANET DLL must remain at
WNTR's expected wntr/epanet/libepanet/windows-x64/epanet22.dll path.
The WNTR EPANET toolkit loads this library with ctypes.

The desktop spec deliberately excludes Streamlit, Plotly, Matplotlib,
Tkinter, IPython, Jupyter and pytest. NumPy/SciPy/Pandas native dependencies
are handled by PyInstaller's standard hooks. The spec explicitly collects
WNTR's EPANET, simulation and network submodules, openpyxl (loaded lazily by
pandas for Excel input), plus the WDS algorithm, desktop adapter and
plugin-sandbox modules used through dynamic imports.

## Build

Use the repository's Windows x64 Python 3.12 virtual environment. PyInstaller
is available through the desktop-build optional dependency:

    .\.venv\Scripts\Activate.ps1
    python -m pip show pyinstaller
    cd desktop
    npm run build:python
    npm run build
    npm run tauri build

If PyInstaller is not installed, install the declared build extra from the
repository root with python -m pip install -e ".[desktop-build]".

The Tauri beforeBuildCommand runs the Python sidecar build before the
frontend build. The NSIS bundle embeds python-runtime/dist/wds-python-runtime
under its python-runtime resource directory.

For development, tauri dev continues to use the source virtual environment.
WDS_DESKTOP_PYTHON remains an explicit developer override.
A release build uses the bundled wds-python-runtime.exe; it does not
depend on the repository checkout or a system Python installation.

## Smoke test

After npm run build:python, verify the executable and worker script exist:

    $runtime = ".\desktop\python-runtime\dist\wds-python-runtime"
    Test-Path "$runtime\wds-python-runtime.exe"
    Test-Path "$runtime\_internal\wds_optimizer\plugin_sandbox\worker_main.py"
    Test-Path "$runtime\_internal\wntr\epanet\libepanet\windows-x64\epanet22.dll"

Then run the adapter handshake and clean shutdown through the frozen
executable. Run the following Python snippet from the repository root:

    import subprocess
    from pathlib import Path

    exe = Path(r"desktop/python-runtime/dist/wds-python-runtime/wds-python-runtime.exe")
    request = b'{"protocol_version":1,"request_id":"packaging-smoke","type":"shutdown","payload":{}}\n'
    proc = subprocess.Popen([str(exe), "--desktop-adapter"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = proc.communicate(request, timeout=45)
    print("exit:", proc.returncode)
    print("stdout:", out.decode("utf-8", "replace"))
    print("stderr:", err.decode("utf-8", "replace"))
    if proc.returncode != 0 or b'"type":"ready"' not in out:
        raise SystemExit("Frozen adapter smoke test failed")

Finally, install and launch the NSIS installer on a clean Windows account
or machine without the repository virtual environment. Verify network
loading, optimization, cancellation, and plugin execution. A successful
PyInstaller build alone is not release acceptance.

## Known boundary

This milestone packages the adapter and plugin worker. It does not yet
establish Windows Job Object containment for the Tauri adapter process tree.
That lifecycle hardening is a separate M4 task and must be completed before
claiming that adapter descendants are guaranteed to terminate with the app.

Plugin modules remain external user-provided files. Their imports must be
available in the bundled runtime; arbitrary third-party dependencies are
not automatically installed or bundled by this sidecar.
