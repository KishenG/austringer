import pathlib
import subprocess
import sys

from tharness import check, done

SENTENCE = ("This product includes software developed by UncleCode (https://x.com/unclecode) "
            "as part of the Crawl4AI project (https://github.com/unclecode/crawl4ai).")
root = pathlib.Path(__file__).resolve().parent.parent
check("NOTICE carries the attribution", SENTENCE in (root / "NOTICE").read_text())
check("README carries the attribution", SENTENCE in (root / "README.md").read_text())
out = subprocess.run([sys.executable, "-m", "austringer", "--help"], capture_output=True,
                     text=True, cwd=root).stdout
check("--help carries the attribution", SENTENCE in out.replace("\n", " ") or SENTENCE in out)
done()
