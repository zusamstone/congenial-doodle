# AI Studio

Chat with AI models that run on your own PC. Nothing you type leaves it.

- **Chat** with streamed replies, visible thinking, editing, retrying, and saved chats
- **Find models** on Hugging Face, sorted by trend, downloads, likes or date
- **Know what fits**: the app reads your graphics card and memory, labels every model, and picks the version that suits your PC
- **Download** with progress, resume and checksum checks

It runs models with [llama.cpp](https://github.com/ggml-org/llama.cpp), which the app downloads ready-made for your graphics card. No compiler is needed.

## Install on Windows

1. Get [Python 3.11+](https://www.python.org/downloads/) and [Node.js 22.12+](https://nodejs.org/), or run:
   ```
   winget install Python.Python.3.13
   winget install OpenJS.NodeJS.LTS
   ```
2. Download this repository and double-click `first-install.bat`.
3. Double-click `start.bat`. Open **Find models**, download one marked *Best for this PC*, and start chatting.

Close the black window to quit. Run `update.bat` to get a newer version.

With an NVIDIA card, keep its driver up to date, because the fastest engine builds need a recent one.

## Where things are

| What | Where |
| --- | --- |
| Chats and settings | `data/database` |
| Models | `data/models`, or the folder you choose in Settings. An LM Studio models folder works |
| Logs | `data/logs` |

Models that need a Hugging Face login also need your token as `HF_TOKEN` in `backend/.env`.

## Develop

macOS and Linux work too, but only Windows has scripts and is tested automatically.

```bash
python -m venv .venv && . .venv/bin/activate
npm run install-all
npm run dev        # Interface on http://localhost:5173, API on http://127.0.0.1:8000
npm test
npm run lint
npm run build && npm start
```

| Folder | Contents |
| --- | --- |
| `backend/engine` | Installs llama.cpp and runs its server |
| `backend/hub` | Model search, downloads, and the estimate of what fits (`fit.py`) |
| `backend/api/routes` | The API |
| `frontend/src` | The interface |
| `scripts/smoke_test.py` | Uses the installed app for real, on Windows, for every pull request |

## Not connected yet

`electron/`, `backend/embeddings`, `backend/context` and `backend/models` hold earlier work that the app doesn't use. `FEATURES.md`, `ROADMAP.md`, `ARCHITECTURE.md`, `PROJECT_STATUS.md`, `BACKEND_SETUP_STATUS.md` and `docs/` describe the original plan, not what exists.

## License

MIT
