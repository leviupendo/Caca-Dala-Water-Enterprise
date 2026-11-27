"""Builds the free website into docs/ (what GitHub Pages serves).
Run from the project folder:  python tools/build_site.py
"""
import hashlib
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs"
SRC = [
    ("app/static/app.js", "app.js"), ("app/static/app.css", "app.css"),
    ("app/static/icon-192.png", "icon-192.png"), ("app/static/icon-512.png", "icon-512.png"),
    ("app/static/manifest.webmanifest", "manifest.webmanifest"),
    ("web/index.html", "index.html"), ("web/local-engine.js", "local-engine.js"),
    ("web/local-ui.js", "local-ui.js"), ("web/register-sw.js", "register-sw.js"),
]


def main() -> None:
    OUT.mkdir(exist_ok=True)
    h = hashlib.sha256()
    for src, dst in SRC:
        data = (ROOT / src).read_bytes()
        h.update(data)
        (OUT / dst).write_bytes(data)
    sw = (ROOT / "web/sw.js").read_text().replace("__VERSION__", h.hexdigest()[:10])
    (OUT / "sw.js").write_text(sw)
    (OUT / ".nojekyll").write_text("")
    print("Built", OUT, "version", h.hexdigest()[:10])


if __name__ == "__main__":
    main()
