# AdminCore: instructions for Claude

## Read first: shared platform notes

Before any work on **hosting, accounts, databases, outside services, the POS–AdminCore bridge, feature keys, plans or prices**, read `C:\Users\viswa\OneDrive\Desktop\taskoora-shared\TASKOORA_PLATFORM.md`.

It is shared with the POS project's chat.

- **Before choosing any new hosting or service,** check its section 3, so both projects stay on the same providers.
- **When you change something shared** (hosting, bridge fields, feature keys, plans or prices), add one dated line to its change log, newest first, starting with "AdminCore".
- **Never write passwords, keys, database URLs or customer data in it.**

## Project rules

- Only change this project. The POS lives in `C:\Users\viswa\OneDrive\Desktop\viswa pos table error`. Write POS changes as a prompt for the POS chat; do not edit it from here.
- The founder is not technical. Explain in plain words, plan in stages, and get approval before substantial or irreversible changes, including pushing to `master` (which deploys live).
- Never ask the founder to paste keys or passwords into chat. Say which dashboard field to fill in instead.
- Never create test data in a real business. Use test fixtures, or a business clearly named "TEST".
- Give reports, lists and prompts for other chats in the chat itself, not as files in this project.

## Working in this repository

- System map: `docs/ARCHITECTURE.md`.
- POS bridge contract: `docs/pos-phase1-contract.md`.
- Backend Python files use CRLF line endings; keep them.
- Tests:
  - backend: from `backend/`, run `JWT_SECRET=ci .venv/Scripts/python.exe -m unittest discover -p "test_*.py"`. In tests, patch shared names with `testing_support.patch_shared`.
  - frontend: from `frontend/`, run `CI=true npx craco test --watchAll=false` and `CI=true npm run build` (warnings fail the build).
