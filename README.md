<img src="packaging/icon.svg" width="96" alt="">

# Congenial Doodle

Chat with AI models that run on your own PC. Nothing you type leaves it.

- **Chat** with streamed replies, visible thinking, editing, retrying, and saved chats
- **Long chats keep going**: the app shortens them with a summary that you can read and change
- **Files and pictures**: ask about documents, even long ones, and show pictures to models that can see
- **Making pictures**: ask for one in a chat. The app has its own generator and a short list of image models that says what your PC can run, or it uses ComfyUI or a Stable Diffusion web UI. The chat model leaves the graphics card meanwhile, and comes back
- **Work with your files**: let a model read a folder and propose changes, which wait until you have looked at them
- **Find models** on Hugging Face, sorted by trend, downloads, likes or date
- **Know what fits**: the app reads your graphics card and memory, labels every model, and picks the version that suits your PC
- **Already use LM Studio?** Its models show up here too, without downloading them again
- **Compare models**: write a reply again with another one, and switch with Ctrl + M
- **Adjust each model** with settings in plain words that show the memory they need, and warn before a choice won't fit. Leave room on the graphics card for a game, and test how fast a model writes
- **Other apps** on your PC can use your models through an OpenAI-style address, if you start the local server. Its page shows the loaded model and what is being asked, and can keep a log
- **Download** with progress, resume and checksum checks

It runs models with [llama.cpp](https://github.com/ggml-org/llama.cpp), and makes pictures with [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp). The app downloads both ready-made for your graphics card, the second one only if you want pictures. No compiler is needed.

## Install on Windows

1. Download `Congenial-Doodle-Setup.exe` from [Releases](https://github.com/zusamstone/congenial-doodle/releases) and open it. It doesn't need an administrator.
2. Open **Congenial Doodle** from the Start menu.
3. Open **Find models**, download one marked *Suggested for this PC*, and start chatting.

Windows may say it protected your PC, because the program isn't signed with a paid certificate. Choose **More info**, then **Run anyway**.

To update, install the newer version over the old one. With an NVIDIA card, keep its driver up to date, because the fastest engine builds need a recent one.

## Where things are

Everything is in `%LOCALAPPDATA%\Congenial Doodle\data`. Updating or uninstalling the app leaves it alone, so delete that folder yourself to remove your chats and models.

| What | Where |
| --- | --- |
| Chats and settings | `database` |
| Models | `models`, or the folder you choose in Settings, where you can also add folders on other drives. An LM Studio models folder works |
| Logs | `logs` |

Models that need a Hugging Face login also need your access token, in Settings.

## Develop

Run from source, the app keeps its data in `data/` and its settings in `backend/.env`. macOS and Linux work this way too, but only Windows has an installer and is tested automatically.

```bash
python -m venv .venv && . .venv/bin/activate
npm run install-all
npm run dev        # Interface on http://localhost:5173, API on http://127.0.0.1:8000
npm test
npm run lint
npm run build && npm start
```

To build the installer, use Windows with [Inno Setup 6](https://jrsoftware.org/isdl.php), run `pip install --require-hashes -r backend/requirements-build.lock` and then `python packaging/build.py`. Every pull request builds one too, under the CI run's artifacts. Pushing a tag such as `v0.3.0` publishes it as a release.

| Folder | Contents |
| --- | --- |
| `backend/engine` | Installs llama.cpp and runs its server |
| `backend/hub` | Model search, downloads, and the estimate of what fits (`fit.py`) |
| `backend/api/routes` | The API |
| `frontend/src` | The interface |
| `packaging` | The Windows program, its installer and the icon |
| `scripts/smoke_test.py` | Uses the installed app for real, on Windows, for every pull request |

## License

MIT
