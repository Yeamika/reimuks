"""Retain package ownership while dropping stale inode metadata after host staging."""
from pathlib import Path
import stat


def state_fields(line):
    return dict(field.split('=', 1) for field in line.split(','))


def compatible_type(actual, saved):
    # A fakeroot mknod can be represented by an ordinary file on the host.
    return actual == saved or (actual == stat.S_IFREG and saved in (stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO))


def snapshot(root):
    result = {}
    for path in [root, *root.rglob('*')]:
        info = path.lstat()
        result[str(path.relative_to(root))] = (info.st_dev, info.st_ino,
            info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return result


def reconcile(source, destination, root, previous):
    current = snapshot(root)
    changed = set()
    types = {}
    modes = {}
    previous_names = {}
    for name, info in previous.items():
        previous_names.setdefault(info[:2], set()).add(name)
    current_names = {}
    for name, info in current.items():
        key = info[:2]
        current_names.setdefault(key, set()).add(name)
        types[key] = stat.S_IFMT(info[2])
        modes[key] = info[2]
        old = previous.get(name)
        # Adding children changes directory timestamps but not its ownership.
        unchanged = old is not None and (old[:3] == info[:3] if stat.S_ISDIR(info[2]) else old == info)
        if not unchanged:
            changed.add(key)
    retained = []
    for line in source.read_text().splitlines():
        fields = state_fields(line)
        key = (int(fields['dev'], 16), int(fields['ino']))
        fake_type = stat.S_IFMT(int(fields['mode'], 8))
        actual = types.get(key)
        if compatible_type(actual, fake_type) and previous_names.get(key, set()) & current_names.get(key, set()):
            if key in changed:
                fields['mode'] = f'{modes[key]:o}'
                line = ','.join(f'{k}={v}' for k, v in fields.items())
            retained.append(line)
    destination.write_text(''.join(line+'\n' for line in retained))
    return len(retained)


def relocate(source, destination, original, copied):
    """Translate saved package ownership to a fresh copy's device/inode keys."""
    mapping = {}
    types = {}
    for path in [original, *original.rglob('*')]:
        old = path.lstat()
        new = (copied/path.relative_to(original)).lstat()
        key = (old.st_dev, old.st_ino)
        mapping[key] = (new.st_dev, new.st_ino)
        types[key] = stat.S_IFMT(old.st_mode)

    lines = source.read_text().splitlines()
    # A remounted volume may receive another device number while keeping every
    # inode. Only rebase a single filesystem when the whole saved state matches
    # live inodes and types. A handful of entries is too weak a match to
    # distinguish a remount from an unrelated filesystem with reused inodes.
    live_devices = {dev for dev, _ in mapping}
    old_device = new_device = None
    if len(live_devices) == 1 and len(lines) >= 8:
        live_device = next(iter(live_devices))
        saved_device = int(state_fields(lines[0])['dev'], 16)
        if saved_device != live_device:
            for line in lines:
                fields = state_fields(line)
                key = (live_device, int(fields['ino']))
                if (int(fields['dev'], 16) != saved_device
                        or not compatible_type(types.get(key), stat.S_IFMT(int(fields['mode'], 8)))):
                    break
            else:
                old_device, new_device = saved_device, live_device

    records = []
    for line in lines:
        fields = state_fields(line)
        dev = int(fields['dev'], 16)
        key = (new_device if dev == old_device else dev, int(fields['ino']))
        if compatible_type(types.get(key), stat.S_IFMT(int(fields['mode'], 8))):
            dev, ino = mapping[key]
            fields.update(dev=f'{dev:x}', ino=str(ino))
            records.append(','.join(f'{k}={v}' for k, v in fields.items()))
    if not records:
        raise ValueError('Saved fakeroot ownership does not match the configured rootfs')
    destination.write_text(''.join(line+'\n' for line in records))
