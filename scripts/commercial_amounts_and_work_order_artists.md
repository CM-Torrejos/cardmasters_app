# Commercial amount and Work Order artist backfills

Run from the app directory after deploying this version and migrating the site. Each launcher prints its site and its private JSON Lines audit path. Add `--preview` to inspect changes, or `--10` to limit a preview or apply run to ten changed Sales Order groups or Work Orders. Each batch commits together. Rerun to continue an interrupted apply.

| Environment | Commercial amounts | Work Order artists |
| --- | --- | --- |
| Local | `./run_local_commercial_amounts` | `./run_local_wo_artists` |
| Staging | `./run_staging_commercial_amounts CONTAINER SITE` | `./run_staging_wo_artists CONTAINER SITE` |
| Production | `./run_prod_commercial_amounts` | `./run_prod_wo_artists` |

The commercial job checks all Sales Orders and all linked Credit Memos, including cancelled records. Each memo uses the order's grand total less that memo's sponsorship. Only a submitted memo reduces the order's commercial amount. Correcting an order also refreshes its outstanding balance. The audit flags orphan memos and conflicting submitted sponsorships. If approved sponsorship exceeds the current order total, the audit flags the entire order group for review and skips its writes. In a conflict between nonnegative amounts, each memo can be corrected independently and the order is left for review.

The artist job fills empty Work Order multiselects from the active Artist Card for the linked Sales Order. It copies unique artists in card order. When multiple cards match, it uses the Work Order's linked card if that resolves the choice and reports other ambiguous matches. Work Orders with existing assignments, no active card or no source artists are skipped. All Work Order statuses are included.

If a site's Artist Cards still use the legacy Artist, Artist 2 and Artist 3 fields, run the existing `run_local_artist_card_artists`, `run_staging_artist_card_artists CONTAINER SITE` or `run_prod_artist_card_artists` launcher first. Then preview the Work Order artist job again to see the expanded coverage.
