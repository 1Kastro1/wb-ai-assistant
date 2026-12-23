#!/usr/bin/env bash
# Remove only older known backup copies after two full verified sets are retained.
set -Eeuo pipefail
umask 077
cd /srv/wb-ai-assistant
exec 8>/var/lock/wb-assistant-update.lock
flock -n 8 || { echo 'STOP: another update/backup is running'; exit 1; }
root=/var/backups/wb-ai-assistant
test -d "$root" && test ! -L "$root"
exec 9>"$root/.backup.lock"
flock -n 9 || { echo 'STOP: backup is running'; exit 1; }
rel=49299233496c5f352ad710874d5450f6df867680
test "$(git rev-parse HEAD)" = "$rel" || { echo 'STOP: unexpected release'; exit 1; }
test -z "$(git status --porcelain --untracked-files=no)"
test "$(docker compose exec -T backend python -c "import os; print(os.environ.get('WB_RELEASE_SHA',''))")" = "$rel"
test "$(docker compose exec -T worker python -c "import os; print(os.environ.get('WB_RELEASE_SHA',''))")" = "$rel"
data_mount=$(docker volume inspect -f '{{ .Mountpoint }}' wb-ai-assistant_wb_data)
test -d "$data_mount/backups"
mode=${1:-plan}
[[ "$mode" == plan || "$mode" == apply ]] || exit 2
if [[ "$mode" == apply ]]; then
  python3 deploy/check_release_health.py --origin "http://$(docker compose port frontend 3000)" --expected-release "$rel"
fi
python3 - "$mode" "$root" "$data_mount/backups" <<'PY'
import os, sys, re, json, pathlib
sys.path.insert(0, str(pathlib.Path.cwd() / 'deploy'))
from backup_retention import verify, plan, apply
mode, root, data = sys.argv[1:]
p = pathlib.Path(root)
stamps = sorted((x.name.removesuffix('.verified.json') for x in p.iterdir()
                 if re.fullmatch(r'\d{8}T\d{6}Z\.verified\.json', x.name) and not x.is_symlink()), reverse=True)
if len(stamps) < 2:
    raise SystemExit('STOP: fewer than two full backup manifests; no deletion')
latest, keep = stamps[:2]
pointer = p / 'latest-verified'
if pointer.is_symlink() or pointer.read_text().strip() != latest:
    raise SystemExit('STOP: latest-verified pointer mismatch; no deletion')
for stamp in (latest, keep):
    verify(root, stamp)
result = plan(root, keep, data)
print('KEEP:', latest, keep, flush=True)
print('OLDER FILES:', len(result['files']), flush=True)
print('RECLAIM GiB:', round(result['remove_bytes'] / 1024**3, 3), flush=True)
# Review the exact list before applying. Plan file is locked down and stored
# alongside backups, not under world-writable /tmp.
receipt = p / '.old-backup-cleanup-plan.json'
summary = {'latest': latest, 'keep': keep, 'result': result}
if mode == 'plan':
    tmp = p / ('.old-backup-cleanup-plan.%d.tmp' % os.getpid())
    with tmp.open('x') as out:
        json.dump(summary, out)
    tmp.replace(receipt)
    print('PLAN OK: no files deleted', flush=True)
else:
    if receipt.is_symlink() or not receipt.is_file() or json.loads(receipt.read_text()) != summary:
        raise SystemExit('STOP: backup plan changed; rerun plan first')
    applied = apply(root, keep, data)
    if applied != result:
        raise SystemExit('STOP: unexpected result; inspect before retry')
    print('CLEANUP OK: removed', len(applied['files']), 'older backup files', flush=True)
    print('FREED GiB:', round(applied['remove_bytes'] / 1024**3, 3), flush=True)
    for stamp in (latest, keep):
        verify(root, stamp)
    print('TWO VERIFIED BACKUPS RETAINED', flush=True)
PY
df -h "$root"
