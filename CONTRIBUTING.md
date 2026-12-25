# Contributing to STOWPOST

STOWPOST is licensed under `GPL-3.0-only`. All contributions must preserve open-source self-hostable operation with zero proprietary control-plane dependencies.

## Development Setup
1. Create a Python 3.11+ virtual environment and install `requirements.txt`.
2. Install console dependencies in `apps/console` (`npm install`).
3. Run the verification suite before submitting a pull request:
   - `.venv/Scripts/python -m pytest tests -v`
   - `npm --prefix apps/console run build`
4. Keep Telegram integration optional and verify that local storage and S3 pathways work without Telegram credentials.
