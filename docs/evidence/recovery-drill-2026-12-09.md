# Recovery drill, 2026-12-09 03:08 UTC

**Result: PASSED**

A backup of the development database was restored into a scratch database and checked.

| Check | Result |
|---|---|
| The live database did not change while the backup ran | passed |
| The backup restored into an empty database without errors | passed |
| Every one of the 151 tables came back with the same number of rows | passed |
| The audit chain of each of the 25 customers checks out in the restored copy (519193 entries) | passed |
| No stored value needs a key this environment does not hold (112736 encrypted values, on 1 key(s)) | passed |
| The work still to do came back exactly as it was (38 unsent or open items across 25 customers) | passed |
| All 1 encrypted display names still decrypt with our keys | passed |

- Backup size: 169085 KiB. Backup took 13.0 s; restore took 24.5 s.
- Tables compared: 151. Rows in total: 1653122.

**What this does not prove:** a regional failover, a restore on different hardware, a restore time at production size, or that backups are taken on a schedule and kept somewhere safe. Those need the hosting decisions (backlog, production setup).
