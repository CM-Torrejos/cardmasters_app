# Sales Order and Credit Memo backfill

Run from the app directory on each host after deploying this version and migrating the site's schema. The launcher prints the target site and saves a JSON Lines audit in its private files directory.

| Environment | Preview | Apply |
| --- | --- | --- |
| Local | `./run_local_so_cm_sync --preview` | `./run_local_so_cm_sync` |
| Staging | `./run_staging_so_cm_sync CONTAINER SITE --preview` | `./run_staging_so_cm_sync CONTAINER SITE` |
| Production | `./run_prod_so_cm_sync --preview` | `./run_prod_so_cm_sync` |

On staging, supply the backend container name and Frappe site directory name. The default bench path inside the container is `/home/frappe/frappe-bench`. Set `BENCH_PATH` for a different staging layout. The production launcher uses `erpnext-one-backend-1` and `erp-new.cardmastersph.com`.

Append `--10` to any command to process the first ten Sales Orders with changes to the order or its memos. An unlimited rerun picks up the remaining differences.

All Sales Order statuses are included. Active memos recalculate Commercial Amount from the order’s current grand total less their sponsored amount. A submitted memo applies that deduction to the order. Orders without a submitted memo use their grand total. Closed orders get zero outstanding. Other orders use the app's existing balance calculation, which subtracts invoice payments and any remaining unallocated advance and floors the balance at zero. Every linked Credit Memo takes the order's branch and transaction date, including draft and cancelled memos.

Apply writes only changed fields, preserving modification timestamps. Each batch of up to 200 Sales Orders commits together. The audit records old and proposed values before each write batch, followed by a commit marker. Re-run after interruption, then preview to check for remaining differences. Missing order links, and conflicting submitted sponsorship amounts are reported as issues with a nonzero exit status. Ambiguous order amounts are left for review while closed balances and linked memo branch and date corrections proceed.

## Approved duplicate Credit Memo merges

Use `--merges-only --preview` with any launcher to simulate the two approved orders on that site. The normal full migration includes these merges. Each preview prints the memo to keep, the memo to cancel and the recalculated amounts, and records the individual source amounts in the audit.

| Sales Order | Keep submitted | Cancel | Local combined sponsored | Local commercial |
| --- | --- | --- | ---: | ---: |
| SO-035649 | CM26-00005 | CM26-00006 | 414 | 7,722 |
| SO-044316 | CM26-00074 | CM26-00083 | 1,650 | 0 |

The script calculates these amounts from each site's two submitted memos and the linked order's grand total. Apply updates the retained memo, calls Frappe's cancellation on the duplicate, and syncs the order in the same transaction. If cancellation raises an error, the current batch rolls back. Once a pair has merged, a rerun deducts the surviving memo's sponsorship from the current order total.
