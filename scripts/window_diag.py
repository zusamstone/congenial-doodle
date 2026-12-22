import logging, os, subprocess, sys, tempfile, threading, time
import httpx, psutil
if len(sys.argv) == 1:
    subprocess.run(["reg", "query", r"HKLM\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", "/v", "pv"])
    for i, mode in enumerate(["url", "html", "html-load", "storage", "all"]):
        port = str(9400 + i)
        p = subprocess.Popen([sys.executable, __file__, mode], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            env={**os.environ, "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": f"--remote-debugging-port={port}", "PYWEBVIEW_LOG": "debug"})
        start = time.time(); pages = None
        while time.time() - start < 25:
            try:
                pages = [(x["url"][:60], x["title"]) for x in httpx.get(f"http://127.0.0.1:{port}/json", trust_env=False, timeout=2).json()]
                if pages and time.time() - start > 6: break
            except Exception: pass
            time.sleep(.5)
        print("==", mode, round(time.time() - start, 1), pages, "webview procs", sum(x.name() == "msedgewebview2.exe" for x in psutil.process_iter()), flush=True)
        for c in psutil.Process(p.pid).children(recursive=True): c.kill()
        p.kill(); print(p.communicate()[0][-2500:], flush=True)
    sys.exit()
import webview
mode = sys.argv[1]
logging.getLogger("pywebview").setLevel("DEBUG")
url = "https://github.com"
w = webview.create_window("Diag", **({"url": url} if mode in ("url", "storage") else {"html": "<title>splash</title>hello"}))
def go():
    if mode in ("html-load", "all"):
        time.sleep(1); w.load_url(url)
kw = dict(private_mode=False, storage_path=os.path.join(tempfile.mkdtemp(), "a b", "window")) if mode in ("storage", "all") else {}
webview.start(go, **kw)
