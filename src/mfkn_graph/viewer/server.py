"""`mfkn-graph viewer`: eksportér (hvis nødvendigt) og vis den statiske viewer i browseren via en lokal webserver."""
from __future__ import annotations

import functools
import http.server
import shutil
import threading
import webbrowser
from pathlib import Path

from .. import config

STANDARD_MAPPE = config.DATA_DIR / "viewer"


class _Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # stille
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def zip_mappe(mappe: Path) -> Path:
    """Pak siden som zip til kolleger (de pakker ud og åbner index.html; ingen installation)."""
    return Path(shutil.make_archive(str(mappe.with_name(mappe.name + "-mfkn-praksis")), "zip", root_dir=mappe))


def serve(mappe: Path, port: int = 8765, aabn: bool = True) -> None:
    handler = functools.partial(_Handler, directory=str(mappe))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as srv:
        url = f"http://127.0.0.1:{srv.server_address[1]}/"
        print(f"Viewer kører på {url}  (stop med Ctrl+C)")
        if aabn:
            threading.Timer(0.5, lambda: webbrowser.open(url)).start()
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
