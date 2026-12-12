"""Resolve build storage per invocation or board without binding shared sources."""
import argparse
from dataclasses import dataclass
import os
from pathlib import Path
from boards import valid_board

REPO = Path(__file__).resolve().parents[1]


def shared_root(*, repo=None):
    repo = Path(repo) if repo is not None else REPO
    return Path(os.environ.get('REIMUKS_SHARED_BUILD_ROOT', repo/'build')).expanduser().resolve()


def _path(value):
    return Path(value).expanduser().resolve()


def _board_work(board, shared, override=None):
    if not valid_board(board):
        raise ValueError(f'Invalid board: {board!r}')
    return _path(override or os.environ.get('REIMUKS_BUILD_ROOT') or shared/'boards'/board)


def build_root(board, *, repo=None, override=None):
    return _board_work(board, shared_root(repo=repo), override)


def boot_paths(board, *, repo=None):
    return boot_layout(build_root(board, repo=repo))


def boot_layout(root, *, output=None, source_cache=None):
    work = root/'boot/work'
    output = _path(output or root/'artifacts/boot')
    cache = _path(source_cache or root/'boot-sources')
    locations = (work.resolve(), output, cache)
    for i, first in enumerate(locations):
        for second in locations[i+1:]:
            if first.is_relative_to(second) or second.is_relative_to(first):
                raise ValueError('Boot work, artifacts and source cache must use separate directories')
    return work, output, cache


def kernel_layout(root, profile):
    if not profile.isidentifier():
        raise ValueError('Invalid kernel profile: ' + profile)
    return root/'kernel-build'/profile, root/'kernel-export'/profile


def distribution_layout(root, distribution, architecture):
    return root/'distributions'/distribution/architecture


def package_root(override=None, *, shared=None):
    return _path(override or os.environ.get('REIMUKS_PACKAGE_ROOT') or
                 (shared or shared_root())/'packages')


def user_input_root(board, *, shared=None):
    parent = (shared or shared_root())/'private-overlay-inputs'
    return _path(parent/board if board else parent)


@dataclass(frozen=True)
class BuildPaths:
    board: str | None
    shared: Path
    work: Path
    packages: Path
    user_inputs: Path
    device_inputs: Path | None

    def environment(self, distribution=None):
        env = dict(os.environ)
        env.update(REIMUKS_SHARED_BUILD_ROOT=str(self.shared),
                   REIMUKS_PACKAGE_ROOT=str(self.packages),
                   REIMUKS_BUILD_ROOT=str(self.work))
        for key, value in (('REIMUKS_BOARD', self.board),
                           ('REIMUKS_DISTRIBUTION', distribution)):
            if value:
                env[key] = value
            else:
                env.pop(key, None)
        return env


def resolve_paths(board=None, *, work=None, packages=None, user_inputs=None, device_inputs=None):
    shared = shared_root()
    return BuildPaths(
        board=board, shared=shared,
        work=_board_work(board, shared, work) if board else _path(work or shared/'compose'),
        packages=package_root(packages, shared=shared),
        user_inputs=_path(user_inputs) if user_inputs else user_input_root(board, shared=shared),
        device_inputs=_path(device_inputs or shared/'device-inputs'/board) if board else None,
    )


def temporary_environment(root, env=None):
    """Keep subprocess scratch/cache under the selected output tree."""
    env = dict(os.environ if env is None else env)
    root = Path(root).resolve()
    for key, relative in [('TMPDIR', 'tmp'), ('XDG_CACHE_HOME', 'cache')]:
        path = root/relative
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    return env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--board')
    parser.add_argument('--kind', choices=['board', 'boot', 'shared'], default='board')
    args = parser.parse_args()
    if args.kind != 'shared' and args.board is None:
        parser.error('Select a board with --board')
    try:
        if args.kind == 'boot':
            result = boot_paths(args.board)[1]
        elif args.kind == 'shared':
            result = shared_root()
        else:
            result = build_root(args.board)
    except ValueError as error:
        parser.error(str(error))
    print(result)


if __name__ == '__main__':
    main()
