"""Run the public release's offline regression tests. Use --desktop for isolated WebView2 checks."""
import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UNIT = ('app_update', 'downloads', 'sync_cache', 'recycle_check', 'account_outcomes',
        'browser_identity', 'incremental_sync', 'fav_template_grab', 'personal',
        'recycle_check_frontend', 'sync_cache_frontend')
BROWSER = ('dashboard', 'custom_shortcuts', 'category_rules')
DESKTOP = ('dashboard_desktop', 'downloads_desktop')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--desktop', action='store_true', help='Also check the Windows app on an invisible desktop')
    args = parser.parse_args()
    commands = [['unittest', *('tests.test_' + name for name in UNIT)]]
    commands.extend(['tests.test_' + name] for name in BROWSER)
    if args.desktop:
        commands.extend(['tests.test_' + name, '--desktop'] for name in DESKTOP)
    for command in commands:
        print('Running', *command, flush=True)
        subprocess.run([sys.executable, '-B', '-m', *command], cwd=ROOT, check=True,
                       timeout=300, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


if __name__ == '__main__':
    main()
