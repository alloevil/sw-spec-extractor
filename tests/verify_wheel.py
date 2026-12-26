"""Install a built wheel offline and serve the packaged UI from a clean directory."""

import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from urllib.request import urlopen


def probe(site, expected):
    sys.path.insert(0, str(site))
    from sw_spec_extractor import webui

    if not Path(webui.__file__).resolve().is_relative_to(site):
        raise AssertionError("imported the wrong package")
    if not webui.STATIC_INDEX.is_file():
        raise AssertionError(f"missing packaged UI at {webui.STATIC_INDEX}")
    with webui.create_server("127.0.0.1", 0) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with urlopen(f"http://127.0.0.1:{server.server_port}/", timeout=10) as response:
                if (
                    response.headers.get_content_type() != "text/html"
                    or response.read() != expected.read_bytes()
                ):
                    raise AssertionError("served UI differs from the source")
        finally:
            server.shutdown()
            worker.join()


def verify(dist):
    (wheel,) = dist.resolve().glob("sw_spec_extractor-*.whl")
    script = Path(__file__).resolve()
    expected = script.parents[1] / "src/sw_spec_extractor/static/index.html"
    with tempfile.TemporaryDirectory() as tmp:
        site = Path(tmp).resolve() / "site"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-index",
                "--no-deps",
                "--target",
                str(site),
                str(wheel),
            ],
            cwd=tmp,
            check=True,
        )
        subprocess.run([sys.executable, "-E", str(script), str(site), str(expected)], cwd=tmp, check=True)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        verify(Path(sys.argv[1]))
    else:
        probe(Path(sys.argv[1]), Path(sys.argv[2]))
