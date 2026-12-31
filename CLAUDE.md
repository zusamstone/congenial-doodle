# CLAUDE.md — Congenial Doodle

Guide for AI assistants working with the **Congenial Doodle** codebase (`https://github.com/zusamstone/congenial-doodle`).

## Commands

```bash
npm run install-all  # Install frontend and backend dev dependencies
npm run dev          # Interface on http://localhost:5173, API on http://127.0.0.1:8000
npm test             # Run frontend Vitest and backend pytest suites
npm run lint         # Run ESLint on frontend
npm run build && npm start
```

Backend lint: `ruff check .` (in `backend/`). Windows installer build: `python packaging/build.py` (requires Windows + Inno Setup 6 + `backend/requirements-build.lock`).

## Key rules & architecture

- **Name**: the app is called Congenial Doodle. AI Studio is its old name.
- **Running**: `backend/launch.py` serves the API and the built interface on `127.0.0.1:8000` and shows them in a WebView2 window (pywebview). `packaging/build.py` turns that into `Congenial Doodle.exe` with PyInstaller, and into a per-user installer with Inno Setup. Electron isn't used.
- **Data** of the installed app is in `%LOCALAPPDATA%\Congenial Doodle`, never next to the program, because updates replace that folder.
- **Models** run in llama.cpp's official prebuilt `llama-server`, which `backend/engine/runtime.py` downloads and `backend/engine/server.py` runs. Don't bring back `llama-cpp-python`: it has no Windows wheels on PyPI, so installing it needs a C++ compiler.
- **An engine that can't use the graphics card says nothing** and runs on the processor. So `runtime.find_devices` asks each engine once, `install` tries CUDA, then Vulkan, then the processor, and estimates use `Services.usable_hardware()`. The answer is in `engine/current.json` and `logs/devices-*.log`. Its "offloaded 43/43 layers to GPU" line is no proof.
- **New llama.cpp options** are only passed after `runtime.has_option` finds them in the installed engine's `--help`, because an engine stops at an option it doesn't know.
- **Other programs** must be started inside `runtime.outside_the_app()`, or on Windows they look for libraries in the app's folder.
- **What fits a PC** is decided only in `backend/hub/fit.py`. The search filter, labels, advice and recommended version must all use it, so they never contradict each other. It splits a model between graphics and system memory, and `hub/gguf.py` reads the model's shape for the cache size. A mixture-of-experts model (Qwen4 35B, gpt-oss) is split as llama.cpp's `--fit` does it: everything but the experts on the card, then the experts of as many layers as fit (`Estimate.experts_in_ram`). A lookup table over 4 GiB (Qwen4's) stays on the disk and isn't counted. A search has no shape, so it takes a name such as `35B-A3B` as the sign of experts.
- **What a model file says** is read in `backend/hub/gguf.py`: `purpose_of_file` (from the first part, cheap enough for a list) and `facts_of_file` (past the vocabulary, for one model). The app follows the file: files that can't chat aren't listed, a model never gets more context than it was trained for (`fit.usable_context`), and the sampling settings its maker recommends (`general.sampling.*`) come before the usual ones. llama.cpp applies those itself when a reply doesn't ask for others, so `ModelSettings.for_reply` leaves them out. An `mmproj` that is only for sound is ignored, and `Engine.sees_pictures` is what llama.cpp reports after loading.
- **Messages go to the model in turns** (`in_turns` in `engine/server.py`). Gemma, Mistral and others refuse two messages in a row from the same side, and a stopped reply leaves two questions in a row.
- **Settings of one model** are rows in the settings table with the key `model:<id>` (`ModelSettings` in `backend/services.py`). A field that is missing is decided by the app. The settings panel previews memory with `POST /api/models/settings/preview`, which uses `fit.py` too.
- **The models folders are the list of models** (`backend/library.py`). There is no models table. `AppSettings.own_folders` gives the main folder and those the person added, and `download_path` the one for new models. Ids in the main folder have no prefix, and those in an added folder start with `folder-<hash of its path>:/`. When folders overlap, a model belongs to the innermost one, so it is never listed twice.
- **Models of LM Studio** (`backend/lm_studio.py`) are used where they are, and their ids start with `lm-studio:/`. Find a model with `AppSettings.find_model`, never with `models_path()` alone. `AppSettings.folder_of` gives the folder that a model's projector must be in. The app only reads LM Studio's folder, and of its `settings.json`, which also holds logins, only `downloadsFolder`.
- **What models run on** is the person's choice in `wanted` in `engine/current.json`: `auto`, `Vulkan` or `CPU`. An update keeps it. A person who chose the processor gets no warnings about an unused graphics card.
- **The style of one chat** (creativity, thinking, longest reply) is a row in the settings table with the key `chat:<id>` (`ChatStyle` in `backend/services.py`). It goes before the model's settings. Its creativity is kept for each model used in the chat (`temperatures`), because what suits one model is wrong for the next. Saved instructions keep a style for any model in `default_settings`.
- **Whose setting counts**, from first to last: the chat's for this model, the person's for the model, the maker's in the file, the usual one in Settings. The maker's are shown and never changed. There is no other kind of preset. Don't add one.
- **Downloads** (`backend/hub/downloads.py`): unfinished ones are in `downloads.json`, so they can be continued after a restart. Removing one deletes its `.part` files. Every file is fetched at the commit that its checksum was listed for (`revision`), never at `main`.
- **Paths from requests** go through `inside` in `backend/utils/safe_paths.py` before anything touches the disk. On Windows, only looking at `//server/share` sends the person's login to that server.
- **Versions of a reply** are in `Message.extra["others"]`, and the message itself holds the one that is shown.
- **Dialogs** use `useDialog`, and anything else that Escape closes calls `preventDefault`, because Escape also stops a reply.
- **Replies** stream as one JSON object per line from `POST /api/chat/{id}/reply`. There is no WebSocket.
- **Long chats** (`backend/compaction.py`): before a reply, a chat that has reached the trigger gets a summary of its older messages, stored in `summaries` with the last message it covers. The newest summary goes into the system message, and the messages stay. If that fails, `_generate` leaves out the oldest messages. Every round adds lines below the earlier summary and never shows it to the model, because small models then copy it and forget what is new. Only a summary that has grown too long is rewritten. Judge a change to the prompts with a real model of about 1.7B, and check which facts survive.
- **Attached files** (`backend/attachments.py`): `POST /api/files/read` returns a file's text. It is stored once in `data/attachments`, named after its checksum, and `Message.extra["files"]` points to it (older messages hold the text itself). It goes to the model in front of the question.
- **Files that are too long** (`backend/passages.py`): the newest question gets the parts that share its words. That also finds files that a summary covers. There is no embedding model.
- **What a model can do** is decided only in `backend/hub/abilities.py`. A search looks at the chat template, the name and the list of files, because the Hub's own tags are often wrong. The details also read the start of the `mmproj` file, which says whether it is for pictures, sound or both. `utils/abilities.ts` says which of it works in the app's chats (`works`). Change that when a feature arrives, so that no label promises what the app can't do.
- **Pictures**: a repository's `mmproj` file is downloaded with every version and counts in its size. `Engine.sees_pictures` says whether the loaded model has one that works. Pictures are stored like other attached files.
- **One use at a time** (`backend/card.py`): whatever uses or changes the loaded model takes a turn from `Services.card` first and holds it to the end, a whole reply with its shortening included. Chats go first, then other apps and jobs in order. Another app that needs a different model waits until 2 minutes after the person's last reply (`QUIET_SECONDS`, also written in `CardNote.tsx` and Settings). Call `models.load`, `Engine.unload` and `Engine.install` only while holding a turn.
- **Something else that needs the graphics card**, such as making pictures, uses `async with services.lend_card("Making a picture", release=...)`. It unloads the chat model, waits until the memory is free, and loads the model again afterwards in the background.
- **Each chat keeps its model** (`Chat.model`). A reply names it, and the backend loads it again if something else took its place. In the interface, `modelOf(chatId)` says which model writes next. `engine.model` is only what is loaded now.
- **Unloading**: `Services.unload_when_idle` frees the model after the time in the `unload_after` setting.
- **Settings > Check this PC** (`backend/report.py`) writes the hardware, engine and measured speed as text. It must never contain anything from chats.
- **Other apps** can use the models at `/v1/chat/completions` (`api/routes/other_apps.py`). It is off by default, and only this PC can reach it. Keep it that way. Only the fields in `backend/other_app_requests.py` are passed on, and pictures only as data, never as an address.
- **Interface**: shared state is in `frontend/src/state`.
- **Look**: color schemes are CSS variables in `styles/themes.css`, each with a light and a dark version. Use their Tailwind names (`bg-raised`, `text-muted`), never a fixed color. To add a scheme, add it there, to `SCHEMES` in `utils/appearance.ts` and to the names in `AppearanceSettings.tsx`. `themes.test.ts` fails when a text color can't be read (contrast below 4.5, or 7 for High contrast). What a person chose is in the browser's storage, and `index.html` applies the colors before the first paint.
- **Icons** are from Lucide only. The character is `components/Doodle.tsx`, drawn from the approved icon in `packaging/icon.svg`. Keep the two alike. It is decoration, so words must say the same.
- **Licenses** of everything in the interface are collected into `licenses.txt` by the build, and Settings links to it.
- **The installer** is built only from `backend/requirements-build.lock`, which fixes every version and checksum. After changing the requirements, make it again with the command at its top. CI scans every installer with Windows Defender (`scripts/scan_installer.ps1`). Never add Defender exclusions.
- **Dependencies**: `backend/requirements.txt` holds only what the app uses. Everything in it must have Windows wheels.
- **Checks**: `ruff check .` and `python -m pytest` in `backend`; `npm run lint`, `npm test` and `npm run build` in `frontend`. CI also builds the installer, installs it and uses the app on Windows (`scripts/smoke_test.py`).
