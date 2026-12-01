# Cap Table project storage

My files owns the project identity, location, access and accepted revision. Cap Table generates the portable `.captable` document from PostgreSQL. A save validates both the issuer records and native journal against the accepted revision. The Files transaction commits both together.

| Relation | Key and independent facts |
| --- | --- |
| `node` | Owner, Files item and input digest determine one immutable primitive or container. A primitive retains its exact JSON spelling where the journal checksum requires it. |
| `member` | Owner, Files item, container and position determine one named object field or array member. Object names are unique within a container. Independent collections and sibling members have separate rows. |
| `edition` | Owner, Files item and revision identify the envelope. Holdings, holders and share classes come from their current journal entries. The portable audit event list comes from the journal's indexed events and outcomes. The envelope keeps export metadata and any separate defaults needed by the native editor. |
| `journal_entry` | Owner, Files item, journal key and first edition determine an entry, its position and native representation. A split value uses one normalized root with separate ordered slices. Unchanged entries span revisions. |
| `attachment` | Owner, Files item and relative path identify one original digest. The Files content store keeps the exact uploaded bytes once per digest. |
| `attachment_period` | Owner, Files item, path and first edition determine where the reference is visible. Attachment bytes persist for earlier revisions and native restore points. |

The codec checks ordered issuer IDs, current holder and class links, exact issued share quantities and audit matches. It validates the audit SHA-256 and the native split-collection checksum. It regenerates the portable arrays only when opening or exporting. Native browser audit decisions carry document history. The issuer's separate signed business approvals use WebOS identity and grants.
