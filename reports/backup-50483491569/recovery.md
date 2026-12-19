## CloudDeploy PostgreSQL backup and restore · passed

Run `50483491569` · attempt 1 · commit `d5c4efe3c3b6709bebc389aedfb3727e573663c0`

Custom-format archive, 4,979 bytes. SHA-256 `d2f2de5d5402f75db01d8f30ee435d2beedc5d0afed199017bb7d9a207286f57`.

The runner held the archive in memory. Only measurements and fingerprints are retained.

| Checkpoint | Releases | Samples | Sequence value | Sequence called |
| --- | ---: | ---: | ---: | --- |
| Source | 8 | 74 | 40 | True |
| Full test restore | 8 | 74 | 40 | True |
| After committed loss | 0 | 0 | 1 | False |
| Restored application | 8 | 74 | 40 | True |

The full restore to a clean database and the in-place data restore both matched the source. All release fields, sample values, column definitions, indexes, constraints and sequence state were compared before the API resumed.

- Release SHA-256 `407124876d03478c92c7594ea1b358ebc3db643f38ca003b2c535d71ebd0c4cb`
- Sample SHA-256 `9d3b01c33c7efcac74c150dcf1cbe0cd12e7028f0c076b2cff8ddbfa1bfacd16`
- Schema SHA-256 `b802793e873205bb22f830c1482d20cd31ec6c8f37bd939b5c3d424c0df9b396`

From the committed loss, database verification took **0.822 s** and Service verification took **7.522 s**. The maintenance interval from the pause request through successful Service reads was **16.698 s**.

Both API replicas returned. The Service served the original journal. An authenticated write created release 41 and SQL and FastAPI agreed on all 9 rows.

| Phase | Elapsed | Result |
| --- | ---: | --- |
| Preflight and marker | 0.9238 s | passed |
| Pause API writers | 7.2726 s | passed |
| Capture baseline | 0.1222 s | passed |
| Create backup | 0.1999 s | passed |
| Rehearse full restore | 1.1762 s | passed |
| Commit simulated loss | 0.6855 s | passed |
| Verify empty tables | 0.1872 s | passed |
| Restore application data | 0.4947 s | passed |
| Compare restored database | 0.1400 s | passed |
| Resume API replicas | 6.5622 s | passed |
| Verify Service reads | 0.1375 s | passed |
| Commit and read new release | 0.6579 s | passed |

This is an offline logical recovery drill in temporary kind. Timings include command transport and validation. They do not establish a production recovery objective.
