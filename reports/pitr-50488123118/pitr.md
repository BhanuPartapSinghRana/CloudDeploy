## PostgreSQL point-in-time recovery · passed

Run `50488123118` · attempt 1 · commit `3e483b85b7b4ecb11edad656efd6603b477ca6a0`

Verified a 31,285,552-byte physical backup containing 1,273 manifest entries and no bundled WAL.

Manifest SHA-256 `f79bbb3158558acb632b43b8fd262e864c8e3542470321b81ecc2fe9f0676cc2`

| PostgreSQL event | Time in UTC |
| --- | --- |
| Release 42 committed | `2026-12-19T12:52:26.307841+00:00` |
| Recovery target | **`2026-12-19T12:52:26.587850+00:00`** |
| Release 43 committed | `2026-12-19T12:52:26.602997+00:00` |

PostgreSQL paused at LSN `0/4002110`. The last replayed transaction timestamp was `2026-12-19T12:52:26.307841+00:00`.

Release 42 was present and release 43 was absent. All release fields, dashboard samples and schema checks matched.

| Data | Target | Recovered | SHA-256 of both |
| --- | ---: | ---: | --- |
| releases | 10 | 10 | `d3ea973f5e302b6e46c1b540524dabcbc248e4f13d28202698d389dc73291a76` |
| samples | 72 | 72 | `40140da5d5b65b4b71b995dac1da91b547bdf9f9642ffeae2322502579bac92a` |

Schema SHA-256 `b802793e873205bb22f830c1482d20cd31ec6c8f37bd939b5c3d424c0df9b396`

The release sequence was 42 at the target and 74 after replay. Physical recovery can skip unused sequence values.

Promotion advanced timeline 1 to 2. The isolated copy accepted release 75. The original Service remained on the source and returned its own 11 releases, including the later commit.

From the start of copying the base backup, verification took **2.8950 s** and the first verified write took **3.9990 s**.

| Archived WAL read by PostgreSQL | Bytes | SHA-256 |
| --- | ---: | --- |
| `000000010000000000000003` | 16,777,216 | `1fe4aef3d26c305d898afc72bc3b891d30b2b5813078283c61223ceb89b4c117` |
| `000000010000000000000004` | 16,777,216 | `af3764cccac71e076a55ddc2e68966218ed08a852ae9cdabd5f6e1b100a59ec2` |

| Phase | Elapsed | Result |
| --- | ---: | --- |
| Verify cluster and primary | 1.1794 s | passed |
| Take and verify physical backup | 2.8033 s | passed |
| Commit markers around UTC target | 0.7638 s | passed |
| Switch WAL and verify archive | 0.8538 s | passed |
| Start isolated recovery | 1.6648 s | passed |
| Confirm target pause and WAL reads | 1.0279 s | passed |
| Compare target contents | 0.2021 s | passed |
| Promote and verify a write | 1.1033 s | passed |
| Stop recovery copy | 0.2158 s | passed |
| Verify original Service and journal | 1.0055 s | passed |

The temporary kind pod hosted both servers. The copy accepted only local socket connections. The test did not redirect application traffic or measure production downtime. Physical files were excluded from the reports.
