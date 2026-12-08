"""Image build step: download every RuView firmware bundle the node manager can flash and check
each against the SHA-256 pinned in keep_ruview_nodes.CATALOGUE, so adding a node works offline."""
import hashlib
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import keep_ruview_nodes as k  # noqa: E402

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
for version, bundles in k.CATALOGUE.items():
    for b in bundles:
        dest = out / b.asset
        url = f"{k.RELEASES}/v{version}-esp32/{b.asset}"
        with urllib.request.urlopen(url, timeout=300) as r:
            data = r.read()
        got = hashlib.sha256(data).hexdigest()
        if got != b.sha256:
            sys.exit(f"{b.asset}: sha256 {got} != pinned {b.sha256}")
        dest.write_bytes(data)
        print(f"ok {b.asset} {len(data)} bytes")
