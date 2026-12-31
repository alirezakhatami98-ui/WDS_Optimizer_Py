# WDS Optimizer Desktop PoC

This directory contains the isolated Tauri 2 + React + TypeScript desktop prototype. It does not replace or modify the Python application or the existing Streamlit interface.

## Prerequisites (Windows)

- Node.js 22.12 or newer.
- Rust 1.94 or newer (the minimum is set by the locked Tauri plugin crates and checked in CI) with the MSVC target.
- Microsoft C++ Build Tools with **Desktop development with C++**.
- Microsoft Edge WebView2 Runtime.

See the official Tauri prerequisites: https://v2.tauri.app/start/prerequisites/

## Run in development

From this directory:

```powershell
npm install
npm run tauri dev
```

Build the frontend only:

```powershell
npm run build
```

The desktop shell currently contains three demonstration panels. Dockview saves the workspace layout in local WebView storage under a versioned key. **Reset layout** restores the default arrangement.

## Scope

M1 validates the desktop shell, React integration, Dockview interactions and local layout persistence. It intentionally does not launch Python, access project files, execute algorithms, or load remote content. Those concerns belong to later milestones.
