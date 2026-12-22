#!/usr/bin/env python3
"""Pack mods/usage-sync and the two scripts it runs into one zip for claude.ai/customize/plugins (Add, Upload plugin).

Usage: build_usage_plugin.py [OUT.zip]   (default dist/usage-sync.zip). The same input gives the same bytes.
"""
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = {
    ".claude-plugin/plugin.json": "mods/usage-sync/.claude-plugin/plugin.json",
    "hooks/hooks.json": "mods/usage-sync/hooks/hooks.json",
    "run.sh": "mods/usage-sync/run.sh",
    "statusline.d/usage_sync.py": "scripts/statusline.d/usage_sync.py",
    "statusline.d/ingest_usage.py": "scripts/statusline.d/ingest_usage.py",
}


def build(out):
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as pack:
        for name, source in sorted(FILES.items()):
            info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.external_attr = (0o755 if name.endswith(".sh") else 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            pack.writestr(info, (ROOT / source).read_bytes().replace(b"\r\n", b"\n"))
    return out


if __name__ == "__main__":
    print(build(sys.argv[1] if len(sys.argv) > 1 else ROOT / "dist/usage-sync.zip"))
