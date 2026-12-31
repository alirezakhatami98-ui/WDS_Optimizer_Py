# Dependencies

## Lockfiles

| Ecosystem | Declaration | Lock |
|---|---|---|
| Python, shipped and build | `pyproject.toml` | `requirements/desktop.lock` |
| Python, plus test tools | `pyproject.toml` | `requirements/dev.lock` |
| npm | `desktop/package.json` | `desktop/package-lock.json` |
| Rust | `desktop/src-tauri/Cargo.toml` | `desktop/src-tauri/Cargo.lock` |

Reproducible desktop environment (Python 3.11 to 3.13):

```powershell
python -m pip install --require-hashes -r requirements/dev.lock
python -m pip install --no-deps -e .
cd desktop; npm ci
```

Regenerate the Python locks with uv 0.14.0, using the two commands in
`.github/workflows/dependencies.yml`. Existing pins are kept; add
`--upgrade-package NAME` to move one. Run the full tests after any change to
NumPy, SciPy, pandas or WNTR.

Not covered: the editable install still fetches unpinned `setuptools` and
`wheel` into its isolated build environment. CPython, Node, the Rust toolchain
and WebView2 are not locked. GitHub Actions are pinned by tag, not commit.

## Advisories

`tools/audit_python.py`, `npm audit` and `cargo audit` run in CI. Accepted
advisories are listed with an expiry date in `requirements/audit-exceptions.txt`.

## SBOM

`docs/sbom/wds-desktop.cdx.json` is CycloneDX 1.5, written by `tools/sbom.py`.
`scope: required` means the component is linked, bundled or executed by the
shipped application as far as the lockfiles show; `excluded` means build or
test only. Python scope is derived from the lock's dependency notes and can
include packages PyInstaller leaves out. The committed file takes native
hashes from the Windows WNTR wheel; CI builds a second one from the real
sidecar folder, which also covers NumPy, SciPy and CPython binaries.

## Licences

This is an inventory, not a legal review.

- Shipped components under MPL-2.0: the Rust crates `cssparser`, `dtoa-short`,
  `option-ext` and `selectors`. MPL-2.0 applies per file; keep notices.
- PyInstaller is GPL-2.0 with an exception that permits distributing the
  bootloader inside applications under other licences.
- WNTR is BSD-3-Clause. The EPANET and EPANET-MSX DLLs inside its wheel carry
  no version or licence metadata of their own, so both are recorded as
  unknown or not verified.
- `macholib`, `pefile` and `pywin32-ctypes` are platform build tools whose
  licence was not read on Linux.
- No third-party notice file is generated yet. It is needed before any
  distribution.
