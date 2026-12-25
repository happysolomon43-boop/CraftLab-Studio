#!/usr/bin/env python3
"""Register and index the Stupi9 source through Roblox Reference Studio's native CLI.
No asset bodies are downloaded by setup. Credentials remain in the child environment.
"""
import argparse
import getpass
import os
from pathlib import Path
import re
import subprocess
import sys

SOURCE = 'stupi9'
FOLDER = 'https://drive.google.com/drive/folders/1YDhvA2Sj7iuSU8mNsUSpi4SkAKGcn4Nr'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--studio', type=Path, default=Path(__file__).resolve().parent, help='Extracted upgraded Studio root')
    parser.add_argument('--key-file', type=Path, help='Private file containing only the Drive API key')
    parser.add_argument('--register-only', action='store_true', help='Register the source without network access')
    parser.add_argument('--max-entries', type=int, default=100000, help='Metadata traversal limit')
    parser.add_argument('command', nargs=argparse.REMAINDER, help='Optional Studio CLI arguments after --, instead of setup')
    args = parser.parse_args()
    studio = args.studio.expanduser().resolve()
    if not (studio/'production_studio.py').is_file() or not (studio/'visual_asset_engine'/'external_library.py').is_file():
        parser.error('Point --studio at the extracted Studio with external asset library support installed.')
    if not 1 <= args.max_entries <= 1000000:
        parser.error('--max-entries must be between 1 and 1000000.')
    env = os.environ.copy()
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if args.register_only and command:
        parser.error('--register-only cannot be combined with a forwarded command.')
    key = ''
    if not args.register_only:
        if args.key_file:
            try:
                key = args.key_file.expanduser().read_text(encoding='utf-8-sig').strip()
            except (OSError, UnicodeError):
                parser.error('Could not read the private credential file.')
        elif env.get('STUDIO_DRIVE_API_KEY'):
            key = env['STUDIO_DRIVE_API_KEY'].strip()
        else:
            key = getpass.getpass('Google Drive API key (hidden): ').strip()
        if not re.fullmatch(r'AIza[A-Za-z0-9_-]{35}', key):
            parser.error('The supplied value does not match the expected Google API key format.')
        env['STUDIO_DRIVE_API_KEY'] = key
        # Select the API-key route explicitly for this invocation.
        env.pop('STUDIO_DRIVE_ACCESS_TOKEN', None)

    def run(*words):
        result = subprocess.run([sys.executable, str(studio/'production_studio.py'), *words], cwd=studio, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors='replace')
        for stream, value in ((sys.stdout, result.stdout), (sys.stderr, result.stderr)):
            if value:
                stream.write(value.replace(key, '[redacted]') if key else value)
                stream.flush()
        return result.returncode

    if command:
        return run(*command)
    result = run('visual', 'external-register', SOURCE, FOLDER)
    if result or args.register_only:
        return result
    print('Indexing metadata only; no asset files will be downloaded.', flush=True)
    result = run('visual', 'external-index', SOURCE, '--allow-external', '--max-entries', str(args.max_entries))
    if result:
        print('Source registered; live indexing did not complete. Check network and Google Drive permissions before retrying.', file=sys.stderr)
    return result


if __name__ == '__main__':
    raise SystemExit(main())
