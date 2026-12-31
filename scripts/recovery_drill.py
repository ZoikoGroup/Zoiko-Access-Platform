"""Backup-and-restore rehearsal. DEVELOPMENT ONLY. Run from the project folder with Docker up:

    python scripts/recovery_drill.py

What it proves (the recovery evidence asked for in the Product Orientation document, section 12 item 08,
at the size of one development machine): a backup of the live database can be restored into a fresh
database, every table comes back with the same number of rows, each customer's audit chain still checks
out, encrypted names still decrypt with our keys, no stored value needs a key this environment
does not hold (D-02), and the work still to do (unsent events, emails, texts and push messages,
and the clinics' open work) came back exactly as it was at backup time (D-09), and no live workflow's
restored state disagrees with its stored history (C-09). It does NOT prove a regional failover, a restore on
different hardware, or a restore time at production size.

It writes docs/evidence/recovery-drill-<date>.md and removes the scratch database and the dump file.
It never prints passwords or settings. Exit code 0 only if every check passed.
"""
import datetime as dt
import json
import pathlib
import subprocess
import sys
import time

SCRATCH = "zoiko_drill"
DUMP = "/tmp/zoiko_drill.dump"
ROOT = pathlib.Path(__file__).resolve().parent.parent

COUNTS_SQL = (
    "select table_name, (xpath('/row/c/text()', query_to_xml("
    "format('select count(*) as c from %I.%I', table_schema, table_name), false, true, '')))[1]::text "
    "from information_schema.tables where table_schema='public' and table_type='BASE TABLE' order by 1"
)

VERIFY_CODE = r'''
import json
from django.conf import settings
from django.db import connection
from foundation.cell_context import CellContext, tenant_transaction
from modules.evidence.api import verify_chain
from modules.trust import api as trust

from modules.readiness.api import restore_check

out = {"database": connection.settings_dict["NAME"], "chains": [], "skipped": 0,
       "names_readable": 0, "names_stored": 0, "keys_in_use": {}, "queues": {}, "permissions": {},
       "workflows_disagreeing": 0, "evidence_failing": 0}
with connection.cursor() as c:
    c.execute("select distinct tenant_id from evidence_auditevent")
    tenants = [r[0] for r in c.fetchall()]
    c.execute("select count(*) from trust_actorname")
    out["names_stored"] = c.fetchone()[0]
for tenant in tenants:
    try:
        with tenant_transaction(CellContext(settings.ZOIKO_CELL_ID, tenant)):
            report = verify_chain()
            out["chains"].append({"ok": report.ok, "checked": report.checked, "problem": report.problem})
            out["names_readable"] += len(trust.display_names())
            for key_id, n in restore_check.key_ids_in_use().items():
                out["keys_in_use"][key_id] = out["keys_in_use"].get(key_id, 0) + n
            out["queues"][str(tenant)] = restore_check.queue_state()
            out["permissions"][str(tenant)] = restore_check.permission_state()
            out["workflows_disagreeing"] += restore_check.workflows_disagreeing()
            out["evidence_failing"] += restore_check.evidence_failing()
    except Exception as error:
        out["skipped"] += 1
out["keys_missing"] = restore_check.missing_keys(out["keys_in_use"])
out["policy_fingerprint"] = restore_check.policy_fingerprint()
# D-07 (DEV-466): what retention had anonymised must not come back with the restore.
from modules.retention.api import reapply_all_tenants
out["retention_reapplied"] = reapply_all_tenants()
print("RESULT " + json.dumps(out))
'''


QUEUES_CODE = r'''
import json
from django.conf import settings
from django.db import connection
from foundation.cell_context import CellContext, tenant_transaction
from modules.readiness.api import restore_check

out = {}
permissions = {}
with connection.cursor() as c:
    c.execute("select distinct tenant_id from evidence_auditevent")
    tenants = [r[0] for r in c.fetchall()]
for tenant in tenants:
    with tenant_transaction(CellContext(settings.ZOIKO_CELL_ID, tenant)):
        out[str(tenant)] = restore_check.queue_state()
        permissions[str(tenant)] = restore_check.permission_state()
print("QUEUES " + json.dumps({"queues": out, "permissions": permissions,
                              "policy": restore_check.policy_fingerprint()}))
'''


def live_queues():
    """The live database's work still to do, per customer (D-09, DEV-478)."""
    _, out, err = sh(["docker", "compose", "exec", "-T", "backend", "python", "manage.py", "shell"],
                     input_text=QUEUES_CODE)
    line = next((ln for ln in out.splitlines() if ln.startswith("QUEUES ")), "")
    if not line:
        raise SystemExit(f"could not read the live queues: {err.strip()[-200:]}")
    return json.loads(line[7:])


def sh(args, input_text=None):
    done = subprocess.run(args, capture_output=True, text=True, input=input_text)
    return done.returncode, done.stdout, done.stderr


def permission_regressions(live, restored):
    """The same words as modules/readiness/restore_check.permission_regressions (AT-32, DEV-756)."""
    found = []
    if restored.get("grants_withdrawn", 0) < live.get("grants_withdrawn", 0):
        found.append(f"{live['grants_withdrawn'] - restored.get('grants_withdrawn', 0)} role grant(s) "
                     "withdrawn on the live system are in force again")
    if restored.get("logins_stopped", 0) < live.get("logins_stopped", 0):
        found.append(f"{live['logins_stopped'] - restored.get('logins_stopped', 0)} suspended or closed "
                     "login(s) are active again")
    if restored.get("grants_in_force", 0) > live.get("grants_in_force", 0):
        found.append("the restored copy holds more role grants in force than the live system")
    return found


def restore_check_differences(at_backup, restored):
    """The same words as modules/readiness/restore_check.queue_differences (this script runs outside
    the backend, so it cannot import it)."""
    return [f"{name}: {at_backup.get(name, 0)} at backup, {restored.get(name, 0)} restored"
            for name in sorted(set(at_backup) | set(restored))
            if at_backup.get(name, 0) != restored.get(name, 0)]


def in_db(command):
    """Run a shell command inside the database container (it knows its own user and database name)."""
    return sh(["docker", "compose", "exec", "-T", "db", "sh", "-c", command])


def counts(database_expr):
    code, out, err = in_db(f'psql -U "$POSTGRES_USER" -d {database_expr} -t -A -F "|" -c "{COUNTS_SQL}"')
    if code != 0:
        raise SystemExit(f"could not count rows in {database_expr}: {err.strip()[:200]}")
    rows = {}
    for line in out.strip().splitlines():
        table, _, number = line.partition("|")
        rows[table] = int(number)
    return rows


def run() -> int:
    started = dt.datetime.now(dt.timezone.utc)
    checks: list[tuple[str, bool, str]] = []
    timings: dict[str, float] = {}

    before = counts('"$POSTGRES_DB"')
    live_before = live_queues()
    queues_before = live_before["queues"]
    live_permissions = live_before["permissions"]
    live_policy = live_before["policy"]

    t = time.time()
    code, _, err = in_db(f'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB" -f {DUMP}')
    timings["backup"] = time.time() - t
    if code != 0:
        raise SystemExit(f"backup failed: {err.strip()[:300]}")
    _, size_out, _ = in_db(f"wc -c < {DUMP}")
    size_bytes = int(size_out.strip() or 0)

    after = counts('"$POSTGRES_DB"')
    queues_after = live_queues()["queues"]
    stable = before == after
    checks.append(("The live database did not change while the backup ran", stable,
                   "" if stable else "it changed: run the drill again when nothing is happening"))

    in_db(f'psql -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE IF EXISTS {SCRATCH}"')
    code, _, err = in_db(f'psql -U "$POSTGRES_USER" -d postgres -c "CREATE DATABASE {SCRATCH}"')
    if code != 0:
        raise SystemExit(f"could not create the scratch database: {err.strip()[:300]}")

    t = time.time()
    code, _, err = in_db(f'pg_restore -U "$POSTGRES_USER" -d {SCRATCH} --no-owner --exit-on-error {DUMP}')
    timings["restore"] = time.time() - t
    checks.append(("The backup restored into an empty database without errors", code == 0,
                   "" if code == 0 else err.strip()[:300]))

    restored = counts(SCRATCH) if code == 0 else {}
    differences = [f"{name}: {before.get(name)} before, {restored.get(name)} after"
                   for name in sorted(set(before) | set(restored)) if before.get(name) != restored.get(name)]
    checks.append((f"Every one of the {len(before)} tables came back with the same number of rows",
                   code == 0 and not differences, "; ".join(differences[:5])))

    verify = {}
    if code == 0:
        _, out, err = sh(["docker", "compose", "exec", "-T", "-e", f"POSTGRES_DB={SCRATCH}", "backend",
                          "python", "manage.py", "shell"], input_text=VERIFY_CODE)
        line = next((ln for ln in out.splitlines() if ln.startswith("RESULT ")), "")
        verify = json.loads(line[7:]) if line else {}
    chains = verify.get("chains", [])
    chains_ok = bool(chains) and all(c["ok"] for c in chains) and verify.get("skipped", 1) == 0
    checks.append((f"The audit chain of each of the {len(chains)} customers checks out in the restored copy "
                   f"({sum(c['checked'] for c in chains)} entries)", chains_ok,
                   "" if chains_ok else f"{verify!r}"[:300]))
    in_use = verify.get("keys_in_use", {})
    missing = verify.get("keys_missing", ["?"] if not verify else [])
    checks.append(((f"No stored value needs a key this environment does not hold "
                    f"({sum(in_use.values())} encrypted values, on {len(in_use)} key(s))"),
                   bool(verify) and not missing,
                   f"missing key id(s): {', '.join(missing)}" if missing else ""))
    queue_problems = []
    if queues_before != queues_after:
        queue_problems.append("the live queues changed while the backup ran: run the drill again "
                              "when nothing is happening")
    restored_queues = verify.get("queues", {})
    for tenant in sorted(set(queues_before) | set(restored_queues)):
        for problem in restore_check_differences(queues_before.get(tenant, {}),
                                                 restored_queues.get(tenant, {})):
            queue_problems.append(f"customer {tenant[:8]}: {problem}")
    waiting = sum(sum(q.values()) for q in queues_before.values())
    checks.append(((f"The work still to do came back exactly as it was ({waiting} unsent or open "
                    f"items across {len(queues_before)} customers)"), bool(verify) and not queue_problems,
                   "; ".join(queue_problems[:5])))
    permission_problems = []
    restored_permissions = verify.get("permissions", {})
    for tenant in sorted(set(live_permissions) | set(restored_permissions)):
        for problem in permission_regressions(live_permissions.get(tenant, {}),
                                              restored_permissions.get(tenant, {})):
            permission_problems.append(f"customer {tenant[:8]}: {problem}")
    if live_policy != verify.get("policy_fingerprint"):
        permission_problems.append("the access rules or signed country packs differ from the live system")
    checks.append(("The restored copy brought back no permission the live system had withdrawn, and "
                   "replays the same access rules and signed packs (AT-32)",
                   bool(verify) and not permission_problems, "; ".join(permission_problems[:5])))
    disagreeing = verify.get("workflows_disagreeing", 0)
    checks.append(("No live workflow in the restored copy disagrees with its stored history (C-09)",
                   bool(verify) and disagreeing == 0,
                   f"{disagreeing} workflow(s) frozen: run manage.py check_workflow_history after a real "
                   "restore" if disagreeing else ""))
    failing = verify.get("evidence_failing", 0)
    checks.append(("Every stored file in the restored copy still matches its recorded hash (D-06)",
                   bool(verify) and failing == 0,
                   f"{failing} file(s) failed: run manage.py check_evidence_hashes after a real "
                   "restore" if failing else ""))
    names_ok = bool(verify) and verify.get("names_readable") == verify.get("names_stored")
    checks.append((f"All {verify.get('names_stored', '?')} encrypted display names still decrypt with our keys",
                   names_ok, ""))

    in_db(f'psql -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE IF EXISTS {SCRATCH}"')
    in_db(f"rm -f {DUMP}")

    passed = all(ok for _, ok, _ in checks)
    lines = [f"# Recovery drill, {started:%Y-%m-%d %H:%M} UTC", "",
             f"**Result: {'PASSED' if passed else 'FAILED'}**", "",
             "A backup of the development database was restored into a scratch database and checked.", "",
             "| Check | Result |", "|---|---|"]
    for name, ok, detail in checks:
        lines.append(f"| {name} | {'passed' if ok else 'FAILED' + (' (' + detail + ')' if detail else '')} |")
    lines += ["", f"- Backup size: {size_bytes / 1024:.0f} KiB. Backup took {timings['backup']:.1f} s; "
              f"restore took {timings['restore']:.1f} s.",
              f"- Tables compared: {len(before)}. Rows in total: {sum(before.values())}.", "",
              "**What this does not prove:** a regional failover, a restore on different hardware, a restore "
              "time at production size, or that backups are taken on a schedule and kept somewhere safe. "
              "Those need the hosting decisions (backlog, production setup).", ""]
    folder = ROOT / "docs" / "evidence"
    folder.mkdir(exist_ok=True)
    target = folder / f"recovery-drill-{started:%Y-%m-%d}.md"
    target.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"\nWritten to {target.relative_to(ROOT)}")
    return 0 if passed else 1


def main() -> int:
    try:
        return run()
    finally:                      # even when a step stops the drill, leave no scratch database or dump behind
        in_db(f'psql -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE IF EXISTS {SCRATCH}"')
        in_db(f"rm -f {DUMP}")


if __name__ == "__main__":
    sys.exit(main())
