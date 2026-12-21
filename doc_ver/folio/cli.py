"""Doc-Ver commands use the same local database and services as Desktop."""
import argparse
import os
from pathlib import Path
import sys


def parser():
    root = argparse.ArgumentParser(prog='docver', description='Doc-Ver document version control (Folio engine).')
    commands = root.add_subparsers(dest='command', required=True)
    clone = commands.add_parser('clone', help='Clone a repository using your desktop session')
    clone.add_argument('url')
    clone.add_argument('destination', nargs='?')
    clone.add_argument('--branch')
    clone.add_argument('--server', help='Explicitly select a trusted server; requires an existing desktop sign-in')
    status = commands.add_parser('status', help='Show local working-copy changes')
    status.add_argument('path', nargs='?', default='.')
    remote = commands.add_parser('remote', help='Show the canonical origin')
    remote.add_argument('-v', '--verbose', action='store_true')
    remote.add_argument('--path', default='.')
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'folio.settings')
    import django
    django.setup()
    from django.conf import settings
    from django.core.management import call_command
    from PySide6.QtCore import QLockFile, QSettings
    from .configuration import default_server, migrate_preferences
    from .models import Repository
    from . import service
    # Share the desktop lock: never race migrations, refresh rotation or working-copy writes.
    lock = QLockFile(str(settings.DATA / 'app.lock'))
    if not lock.tryLock(0):
        print('Close Doc-Ver Desktop before running the CLI.', file=sys.stderr)
        return 1
    created = None
    try:
        call_command('migrate', verbosity=0)
        if args.command == 'clone':
            from .cloning import clone
            from .repository_urls import parse_url
            prefs = QSettings('Doc-Ver', 'Desktop')
            migrate_preferences(prefs)
            server = args.server or prefs.value('server', default_server())
            _, (pk, _, name) = parse_url(args.url, server)
            # URL names are display names, never filesystem paths.
            if args.destination is None:
                import re
                name = re.sub(r'[^\w-]', '-', name or f'repository-{pk}').strip('-') or 'repository'
            destination = Path(args.destination or name).absolute()
            if not destination.exists():
                destination.mkdir()
                created = destination
            repo = clone(destination, args.url, trusted_server=server, branch=args.branch,
                         progress=lambda value: print(value, file=sys.stderr))
            print(f'Cloned {repo.remote_url} into {repo.root_path}')
        else:
            path = Path(args.path).resolve()
            candidates = [r for r in Repository.objects.all() if path.is_relative_to(Path(r.root_path))]
            if not candidates:
                raise ValueError('This folder is not a registered Doc-Ver repository.')
            repo = max(candidates, key=lambda r: len(r.root_path))
            if args.command == 'remote':
                if repo.remote_url:
                    if args.verbose:
                        print(f'origin\t{repo.remote_url} (fetch)\norigin\t{repo.remote_url} (push)')
                    else:
                        print('origin')
            else:
                rows = service.scan(repo)
                print(f'On branch {repo.active_branch}')
                for row in rows:
                    print(f"{row['status']}: {row['file_path']}")
                if not rows:
                    print('Working copy is clean.')
        return 0
    except KeyboardInterrupt:
        print('Clone interrupted. Verified objects are retained for retry.', file=sys.stderr)
        return 130
    except Exception as error:
        # Transport errors may contain request URLs. Only application errors are shown.
        print(str(error) if isinstance(error, ValueError) else 'Operation failed. Check your connection and local store, then retry.', file=sys.stderr)
        return 1
    finally:
        if created:
            try:
                created.rmdir()
            except OSError:
                pass
        lock.unlock()


if __name__ == '__main__':
    sys.exit(main())
