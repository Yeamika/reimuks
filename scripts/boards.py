"""Board registry and declared target providers, independent of boot or OS."""
import json
from pathlib import Path
import re


REPO = Path(__file__).resolve().parents[1]


def valid_board(name):
    return isinstance(name, str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]*', name) is not None


def targets(directory, config):
    entries = config.get('build_targets', {})
    if not isinstance(entries, dict):
        raise ValueError(f'{directory.name}: build_targets must be an object')
    providers = {}
    for name, reference in entries.items():
        if not re.fullmatch(r'[a-z][a-z0-9-]*', name) or not isinstance(reference, str):
            raise ValueError(f'{directory.name}: invalid declared target {name!r}')
        source = Path(reference)
        if source.is_absolute() or '..' in source.parts or source.suffix != '.py':
            raise ValueError(f'{directory.name}: invalid builder for {name}')
        script = (directory/source).resolve()
        if not script.is_relative_to(directory.resolve()) or not script.is_file():
            raise ValueError(f'{directory.name}: missing board-local builder for {name}: {source}')
        providers[name] = script
    return providers


def boards(repo=REPO):
    result = {}
    for file in sorted((repo/'devices').glob('*/board.json')):
        config = json.loads(file.read_text())
        if (config.get('schema') != 1 or config.get('board') != file.parent.name
                or not valid_board(file.parent.name) or not isinstance(config.get('architecture'), str)
                or not config['architecture']):
            raise ValueError(f'invalid board description: {file}')
        result[file.parent.name] = (file.parent, config)
    return result
