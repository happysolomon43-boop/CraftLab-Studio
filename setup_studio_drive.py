#!/usr/bin/env python3
"""Register and index an external Google Drive asset source through the Studio CLI.

No asset bodies are downloaded by setup. Credentials remain in the child environment.
Source identifier and folder URL must be provided explicitly via flags or environment:
    --source / STUDIO_DRIVE_SOURCE
    --folder-url / STUDIO_DRIVE_FOLDER_URL
"""
from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
import re
import subprocess
import sys

_SOURCE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_FOLDER_URL_RE = re.compile(r"^https://drive\.google\.com/drive/folders/[A-Za-z0-9_-]{10,}(?:\?.*)?$")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studio", type=Path, default=Path(__file__).resolve().parent, help="Studio root directory")
    parser.add_argument("--source", default=os.environ.get("STUDIO_DRIVE_SOURCE", "").strip(), help="External source slug (env: STUDIO_DRIVE_SOURCE)")
    parser.add_argument("--folder-url", default=os.environ.get("STUDIO_DRIVE_FOLDER_URL", "").strip(), help="Google Drive folder URL (env: STUDIO_DRIVE_FOLDER_URL)")
    parser.add_argument("--key-file", type=Path, help="Private file containing only the Drive API key")
    parser.add_argument("--register-only", action="store_true", help="Register the source without network access")
    parser.add_argument("--max-entries", type=int, default=100000, help="Metadata traversal limit")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="Optional Studio CLI arguments after --, instead of setup")
    args = parser.parse_args(argv)

    studio = args.studio.expanduser().resolve()
    if not (studio / "production_studio.py").is_file() or not (studio / "visual_asset_engine" / "external_library.py").is_file():
        parser.error("Point --studio at a Studio root with external asset library support installed.")
    if not 1 <= args.max_entries <= 1000000:
        parser.error("--max-entries must be between 1 and 1000000.")

    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if args.register_only and command:
        parser.error("--register-only cannot be combined with a forwarded command.")

    if not command:
        if not args.source or not _SOURCE_RE.match(args.source):
            parser.error("Set --source or STUDIO_DRIVE_SOURCE to a valid lowercase identifier ([a-z][a-z0-9_]{0,63}).")
        if not args.folder_url or not _FOLDER_URL_RE.match(args.folder_url):
            parser.error("Set --folder-url or STUDIO_DRIVE_FOLDER_URL to a valid Google Drive folder URL.")

    env = os.environ.copy()
    key = ""
    if not args.register_only:
        if args.key_file:
            try:
                key = args.key_file.expanduser().read_text(encoding="utf-8-sig").strip()
            except (OSError, UnicodeError):
                parser.error("Could not read the private credential file.")
        elif env.get("STUDIO_DRIVE_API_KEY"):
            key = env["STUDIO_DRIVE_API_KEY"].strip()
        else:
            key = getpass.getpass("Google Drive API key (hidden): ").strip()
        if not re.fullmatch(r"AIza[A-Za-z0-9_-]{35}", key):
            parser.error("The supplied value does not match the expected Google API key format.")
        env["STUDIO_DRIVE_API_KEY"] = key
        # Select the API-key route explicitly for this invocation.
        env.pop("STUDIO_DRIVE_ACCESS_TOKEN", None)

    def run(script: str, *words: str) -> int:
        result = subprocess.run(
            [sys.executable, str(studio / script), *words],
            cwd=studio,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
        for stream, value in ((sys.stdout, result.stdout), (sys.stderr, result.stderr)):
            if value:
                stream.write(value.replace(key, "[redacted]") if key else value)
                stream.flush()
        return result.returncode

    if command:
        return run("production_studio.py", *command)
    result = run("visual_asset_studio.py", "external-register", args.source, args.folder_url)
    if result or args.register_only:
        return result
    print("Indexing metadata only; no asset files will be downloaded.", flush=True)
    result = run("visual_asset_studio.py", "external-index", args.source, "--allow-external", "--max-entries", str(args.max_entries))
    if result:
        print("Source registered; live indexing did not complete. Check network and Google Drive permissions before retrying.", file=sys.stderr)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
