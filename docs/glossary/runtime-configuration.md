# Runtime configuration

Part of the [glossary](../../GLOSSARY.md); terms shared across areas live there.

**Runtime bootstrap**:
The one startup operation each executable performs: load the repository `.env` without overriding a non-empty process value, resolve repository configuration, and apply values only where the process environment is unset or empty. Library imports do not perform it. Module: `config.py`; see ADR-0020.
_Avoid_: the redundant `dotenv` package; per-entry-point dotenv setup; import-time configuration.

**Runtime settings**:
The frozen result of the Runtime bootstrap, built once by an executable and passed inward instead of re-reading the environment. Module: `config.py` (`load_runtime_settings()`, `RuntimeSettings`).
_Avoid_: module-level config globals; `os.getenv` outside `config.py`.
