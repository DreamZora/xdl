"""A two-package manifest mirrors the same complete V1 source set."""
from pathlib import Path
import json

from xumi_tools.project import ProjectError, build, resolve


def package(root, dirs, step, answer, compiler):
    provider, top = step['dependency'], step['top']
    private = sorted(step['files'].keys() - {provider, top})
    child = (f'version=1\ntop="{Path(provider).stem}"\nsource="{provider}"\n'
             f'libs={json.dumps(private)}\n[package]\nname="blocks"\nversion="1.0.0"\n')
    caller = (f'version=1\ntop="{Path(top).stem}"\nsource="{top}"\n'
              '[dependencies]\nblocks={path="blocks.toml",version="1.0.0"}\n'
              '[tests]\nrun="run.jsonl"\n[params]\n')
    caller += ''.join(f'{k}={v}\n' for k, v in step['params'].items())
    for folder in dirs.values():
        (folder / 'blocks.toml').write_text(child)
        (folder / 'xumi.toml').write_text(caller)
    cold, warm = [resolve(dirs[mode] / 'xumi.toml') for mode in ['cold', 'warm']]
    lock = warm.lock()
    if lock != cold.lock():
        raise ValueError('non-relocatable lock')
    old = warm.lockfile.read_bytes() if warm.lockfile.is_file() else None
    replaced = bool(old and lock != json.loads(old))
    previous = json.loads(old)['packages']['blocks']['sha256'] if old else {}
    actual = lock['packages']['blocks']['sha256']
    changed = sorted(p for p, value in actual.items() if previous.get(p) != value)
    if set(actual) != {'blocks.toml', provider, *private} or (old and replaced != bool(changed)):
        raise ValueError(f"wrong dependency closure {changed}")
    if replaced:
        try:
            warm.verify_lock()
        except ProjectError as err:
            if err.code != 'E_LOCK' or err.context['changed'][-1] not in changed:
                raise
        else:
            raise ValueError('stale dependency lock was accepted')
    # Updating pins must be transactional even for valid Xumi with a failing test.
    cache = root / 'cache'
    if not answer['ok']:
        for target, store in [(warm, cache), (cold, None)]:
            prior = target.lockfile.read_bytes()
            try:
                build(target.manifest, compiler, write_lock=True, cache=store)
            except ProjectError as err:
                if err.code != step['error']:
                    raise
            else:
                raise ValueError('failed build published a lock')
            if target.lockfile.read_bytes() != prior:
                raise ValueError('failure changed pins')
        return dict(stale=replaced, changed=changed, published=False)
    a = build(warm.manifest, compiler, write_lock=replaced or not old, cache=cache)
    b = build(cold.manifest, compiler, write_lock=True)
    warm.verify_lock()
    if warm.lockfile.read_bytes() != cold.lockfile.read_bytes() or a.artifacts != b.artifacts:
        raise ValueError('cache or lock is stale')
    if any(data != answer['artifacts'][key] for key, data in a.artifacts.items()):
        raise ValueError('project and V1 artifacts diverged')
    hot = build(warm.manifest, compiler, locked=True, cache=cache)
    if hot.artifacts != b.artifacts or any(u['state'] != 'reused' for u in hot.report['units'].values()):
        raise ValueError('locked replay diverged')
    return dict(stale=replaced, changed=changed, published=bool(not old or replaced),
                packages={k: v['state'] for k, v in a.report['units'].items()})
