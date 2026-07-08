# AGENTS.md

## Cursor Cloud specific instructions

### What this project is
Single Python product: **Apple ID 注册状态检测** — a CLI engine that batch-checks whether emails are already registered as Apple IDs by calling Apple's account-creation validation endpoint (`/account/create/validation/appleid`) and reading `accountName.alreadyUsed`. No CAPTCHA. The main entry point is `check_appleid_create.py` (argparse CLI).

### Environment / running
- A Python 3.12 virtualenv lives at `.venv` (created during setup; system package `python3.12-venv` was installed once to enable it). The update script refreshes deps into `.venv`. Activate with `. .venv/bin/activate` before running anything.
- Run the engine directly, e.g. single email: `python check_appleid_create.py test@example.com --no-proxy` or batch: `python check_appleid_create.py emails.txt --no-proxy -o result.txt`. Full options are in `check_appleid_create.py` `main()` / `--help`.
- Requires outbound internet to `account.apple.com`. Direct connection (`--no-proxy`) works from the cloud VM; the `--proxy host:port:user:pass` path needs a real residential proxy (none is configured here).

### Non-obvious caveats
- The engine is Windows-oriented in packaging (VC++ runtime, `license_guard.py` using `ctypes.windll`) but runs fine on Linux: the license check in `main()` is disabled (`pass`), and `license_guard`'s Windows-only calls fail-open (return safe defaults) off-Windows.
- Interface URLs and the `accountName.alreadyUsed` marker are hardcoded at the top of `check_appleid_create.py`, so `_ensure_secrets()`/`content_guard` (the encrypted-config path; `content_guard.py` is not present in the repo root) is short-circuited and never imported. Do not "restore" that path — it is intentionally bypassed.
- No automated test suite. `_archived_tests/` are ad-hoc probe scripts and `test_config.py` / the `测试配置.py`/`自适应配置.py` helpers have hardcoded Windows paths — not runnable as-is. Treat `python -m py_compile <file>` as the lint/syntax check.
- The GUI (`customtkinter`) referenced in `_archived_tests/README.md` lives at `_archived_tests/misc/app.py`; it is archived and not the primary product. `flask`/`psutil` in `requirements.txt` are optional (psutil is imported lazily for CPU stats).
