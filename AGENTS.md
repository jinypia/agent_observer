# Repository Guidelines

## Project Structure & Module Organization

`main.py` is the application entry point. Core behavior lives in `observer/`, with agent-specific readers under `observer/collectors/` and Windows UI integrations under `observer/ui/`. Automated tests are in `tests/`; screenshots and documentation assets are in `docs/` and `assets/`. Packaging and installer definitions are in `packaging/`. Keep generated bundles in `dist/` out of source changes unless a release task requires them.

## Build, Test, and Development Commands

```powershell
.\run.ps1 -Setup     # create .venv and install dependencies
.\run.ps1 -Demo      # run the UI with synthetic agent logs
.\run.ps1            # launch the app normally
.\run.ps1 -Once      # print one snapshot and exit
.\run.ps1 -Watch     # run the headless live table
.\run.ps1 -Test      # run the complete pytest suite
```

For release artifacts, run `powershell -ExecutionPolicy Bypass -File packaging\build.ps1`; the script builds, self-tests, and packages the Windows installer/ZIP.

## Coding Style & Naming Conventions

Use Python 3.12+ conventions, four-space indentation, type hints where they clarify interfaces, and `snake_case` for modules, functions, and variables. Keep comments focused on why non-obvious behavior exists. Preserve the project’s central principle: report unknown values as unknown—never estimate tokens, cost, CPU, or memory.

## Testing Guidelines

Tests use pytest and run without a display. Use `tests/test_<feature>.py`, add regression cases for behavior changes, and use realistic Claude/Codex log shapes for parser tests. Run focused tests with `.venv\Scripts\python.exe -m pytest tests\test_codex.py -q` and the full suite with `.\run.ps1 -Test`. Performance-sensitive changes should include or update `tests/test_performance.py`; shutdown tests exercise real Qt subprocesses.

## Commit & Pull Request Guidelines

Use short, imperative commit subjects such as `Fix observer event parsing`, keeping commits focused. A pull request should describe the user-visible change, include validation commands/results, link an issue when applicable, and include screenshots for UI changes. Do not commit logs or screenshots containing real paths, project names, session IDs, conversations, or spend data.

## Security & Configuration Tips

The app reads local agent telemetry; never paste session logs into issues. Keep credentials in environment variables or ignored local configuration, document new settings, and review changes to logging, filesystem access, process inspection, and network notifications for data exposure.