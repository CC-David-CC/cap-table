# Cap Table project storage

The WebOS storage service owns the project identity, access and accepted revision. Named files keep their location in My files. Cap Table generates the portable `.captable` document from PostgreSQL. A save validates both the issuer records and native journal against the accepted revision. The storage transaction commits both together.

| Relation | Key and independent facts |
| --- | --- |
| `node` | Owner, Files item and input digest determine one immutable primitive or container. A primitive retains its exact JSON spelling where the journal checksum requires it. |
| `member` | Owner, Files item, container and position determine one named object field or array member. Object names are unique within a container. Independent collections and sibling members have separate rows. |
| `edition` | Owner, Files item and revision identify the envelope. Holdings, holders and share classes come from their current journal entries. The portable audit event list comes from the journal's indexed events and outcomes. The envelope keeps export metadata and any separate defaults needed by the native editor. |
| `journal_entry` | Owner, Files item, journal key and first edition determine an entry, its position and native representation. A split value uses one normalized root with separate ordered slices. Unchanged entries span revisions. |
| `attachment` | Owner, Files item and relative path identify one original digest. The Files content store keeps the exact uploaded bytes once per digest. |
| `attachment_period` | Owner, Files item, path and first edition determine where the reference is visible. Attachment bytes persist for earlier revisions and native restore points. |
| `viewer_scope` | Business, project, viewer, issuer, role and holder identify one allowed combination. The matching WebOS grant supplies current membership and revocation. |
| `financing_origin` | Business and portable project ID identify one Files item in that business as the posting source. |
| `funding` | The approval records the issuer route, certificate, signed actor, accepted source edition and exact basis. An Accounting event identifies one funding decision. A replacement points to its prior approval. |
| `funding_reversal` | Each funding approval has at most one linked reversal. Its request ID and Accounting event are also unique. |

The codec checks ordered issuer IDs, current holder and class links, exact issued share quantities and audit matches. It validates the audit SHA-256 and the native split-collection checksum. It regenerates the portable arrays only when opening or exporting. Native browser audit decisions carry document history. The issuer's separate signed business approvals use WebOS identity and grants.

Finance reviewers see issuer certificates and the related approval receipts. Investor and employee readers see securities only for their assigned holders. Managers retain the full project through My files and control the grants. Only the project owner acting as business manager approves financing. A primary share issue commits its signed approval and an existing Accounting outbox event together. The mapped cash and equity accounts must match the issuer currency. The bank statement supplies the actual receipt date and reference. A change to the approved monetary basis requires a linked reversal. A replacement entry waits for that reversal and points to the earlier approval. The accounting receipt carries the accepted destination revision.
# Direct projects and financing destinations

Migration 004 exposes the existing normalized Cap Table codec in the signed-in app catalog. The owner and item identify the catalog entry. An accepted revision identifies its reconstructed issuer records and journal. Each issuer and attachment keeps its existing identity and scope.

Issuer grants and financing events use the existing business and project identities. A manager selects the current accepted Cap Table and Accounting revisions. Either can be a direct project or a named Files item. The two entry points share the same exact financing validation, approval, reversal, reference deduplication and outbox. The runtime role cannot query the underlying metadata projection or issuer tables directly.

## Account retirement

Storage 044 lets the retirement worker detach a named Files listing while an accepted financing receipt still uses its business binding. Cap Table migration 007 archives the current edition for existing eligible issuer scopes. Financing approvals and reversals separately hold their exact source editions through their immutable Files references. Cleanup trims journal and attachment periods to the surviving editions, deletes nodes unreachable from those editions and removes unused financing routes. Current membership and issuer/holder grants still control the read projections. [Restricted-role replay](tests/native.py) · [Lantern retirement](tests/retired_issuers.py)
