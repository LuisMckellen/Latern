# Lantern tests: where a test goes
- `tests/unit/<area>/` small: pure logic, milliseconds, no ports, no processes, no real network.
- `tests/integration/<area>/` medium: real files and processes on a temp state (`LANTERN_HOME` under tmp). Marker `integration` is set from the folder.
- `tests/edge/` forced rare paths, fault injection, concurrency. Marker `edge` is set from the folder.
- `tests/kit/` helpers (fake transport, fake resolver, fake hub); not collected.
- `tests/fixtures/` recorded pages and feeds.

Rules: no test opens a real port it did not start; the hub (8100) and Eule are fakes; no real DNS (a stub resolver is injected); no sleep, use a clock or a wait loop; a bug starts with a failing test.
Run: `PYTHONPATH=~/hub ~/hub/.venv/bin/python -m harness slice` (gate) or `.venv/bin/pytest -m "not integration" tests/unit` while coding.
