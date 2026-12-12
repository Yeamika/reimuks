#!/usr/bin/env python3
"""Select a board and delegate boot firmware compilation to its board project."""
import argparse
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from verify_boot import verify
from output_paths import boot_layout, build_root, temporary_environment
from boards import boards

REPO = Path(__file__).resolve().parents[1]


def previous_manifest(output, board):
    receipt = output/'firmware-manifest.json'
    if not receipt.exists():
        return {}
    previous = json.loads(receipt.read_text())
    if previous.get('schema') != 1 or previous.get('board') != board or 'builds' not in previous:
        raise ValueError(f'Boot output is not a publication for board {board}: {output}')
    if any(part.get('board') != board for part in previous['builds']):
        raise ValueError(f'Boot output builds do not match {board}: {output}')
    return previous


def publish(work, output, *, board, stage):
    """Replace this stage's artifacts while retaining the other stage's identity."""
    verify(work, 'firmware-manifest.json')
    current = json.loads((work/'firmware-manifest.json').read_text())
    if current.get('board') != board or current.get('stage') != stage:
        raise ValueError(f'Boot builder receipt does not match {board}/{stage}')
    receipt = output/'firmware-manifest.json'
    previous = previous_manifest(output, board)
    builds = []
    for build in previous.get('builds', []):
        if current['stage'] == 'all' or build['stage'] == current['stage']:
            continue
        retained = {name: value for name, value in build['artifacts'].items()
                    if name not in current['artifacts']}
        if retained:
            builds.append(dict(build, artifacts=retained))
    artifacts = {name: value for build in builds for name, value in build['artifacts'].items()}
    output = output.resolve()
    def target(name):
        path = (output/name).resolve()
        if output not in path.parents:
            raise ValueError('artifact escapes output directory')
        return path
    for name, expected in artifacts.items():
        data = target(name).read_bytes()
        if len(data) != expected['bytes'] or hashlib.sha256(data).hexdigest() != expected['sha256']:
            raise ValueError('retained artifact identity mismatch: '+name)
    # Check all destinations before replacing any delivered file.
    destinations = {name: target(name) for name in current['artifacts']}
    old_artifacts = previous.get('artifacts', {})
    obsolete = [target(name) for name in old_artifacts
                if name not in artifacts and name not in current['artifacts']]
    output.mkdir(parents=True, exist_ok=True)
    for name, path in destinations.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(work/name, path)
    for path in obsolete:
        path.unlink(missing_ok=True)
    builds.append(current)
    artifacts.update(current['artifacts'])
    record = {'schema': 1, 'board': current['board'], 'builds': builds, 'artifacts': artifacts}
    receipt.write_text(json.dumps(record, indent=2)+'\n')
    result = verify(output, receipt.name)
    (output/'verification.json').write_text(json.dumps(result, indent=2)+'\n')


def build_board(board, directory, config, stage, output=None, source_cache=None,
                jobs=4, inputs=None, *, root=None):
    required = {'uefi', 'efi'} if stage == 'all' else {stage}
    if not required.issubset(config.get('supported_targets', [])):
        raise ValueError(config.get('unavailable_reason', 'selected board boot targets are not implemented'))
    reference = Path(config['boot_builder'])
    if reference.is_absolute() or '..' in reference.parts:
        raise ValueError('Invalid board boot builder path')
    builder = (directory/reference).resolve()
    boot = (directory/'boot').resolve()
    if not any(builder.is_relative_to(p) for p in (directory.resolve(), boot)) or not builder.is_file():
        raise ValueError('Board boot builder must belong to the board or its boot source project')
    work, output, source_cache = boot_layout(build_root(board, repo=REPO, override=root),
                                            output=output, source_cache=source_cache)
    if any(path.is_relative_to(boot) or boot.is_relative_to(path) for path in (work.resolve(), output)):
        raise ValueError('Boot work and artifacts must be outside the boot source project')
    if inputs is not None and not inputs.is_file():
        raise ValueError('Boot inputs must name an existing JSON file')
    with ExitStack() as stack:
        for path in {work.with_name('work.lock'), output.with_name('.'+output.name+'.lock')}:
            path.parent.mkdir(parents=True, exist_ok=True)
            lock = stack.enter_context(path.open('a'))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous_manifest(output, board)
        if work.is_symlink():
            raise ValueError('boot work directory must not be a symlink')
        if work.exists():
            shutil.rmtree(work)
        argv = [sys.executable, str(builder), '--output', str(work.resolve()),
                '--stage', stage, '--jobs', str(jobs), '--source-cache', str(source_cache)]
        if inputs:
            argv += ['--inputs', str(inputs.resolve())]
        env = temporary_environment(work.parent)
        env.setdefault('CARGO_HOME', str(work.parent/'cargo'))
        # Set defaults only for this invocation, leaving the shared runtime free
        # to choose its own outputs when used by another platform.
        subprocess.run(argv, check=True, env=env)
        publish(work, output, board=board, stage=stage)
        shutil.rmtree(work)
    print('Boot artifacts: '+str(output))


def main():
    registry = boards()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['list', 'build'])
    p.add_argument('--board', choices=sorted(registry))
    p.add_argument('--stage', choices=['all', 'uefi', 'efi'], default='all')
    p.add_argument('--output', type=Path, help='artifact directory; default: <board-build>/artifacts/boot')
    p.add_argument('--build-root', type=Path, help='board build directory; shared downloads remain in build/')
    p.add_argument('--source-cache', type=Path)
    p.add_argument('--jobs', type=int, default=4)
    p.add_argument('--inputs', type=Path, help='board-local boot packaging input JSON')
    a = p.parse_args()
    if a.action == 'list':
        for name, (_, config) in registry.items():
            stages = {'efi', 'uefi'} & set(config.get('supported_targets', []))
            if stages:
                print(f'{name}: {config["architecture"]}; {", ".join(sorted(stages))}')
        return
    if not a.board or a.jobs < 1:
        p.error('build requires --board and positive --jobs')
    directory, config = registry[a.board]
    try:
        build_board(a.board, directory, config, a.stage, a.output, a.source_cache,
                    a.jobs, a.inputs, root=a.build_root)
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        p.exit(1, str(error)+'\n')


if __name__ == '__main__':
    main()
