"""Check scoped Cap Table access through the owner's credit retirement."""
from contextlib import contextmanager
from hashlib import sha256
import json
import secrets
import time
from uuid import uuid4

import psycopg


def verify(database, fixture, accepted, *, cleanup=False):
    allowed=("webos_qa_retired_cap_table_package01",) if cleanup else (
        "webos_qa_lantern_financing_verified01", "webos_qa_retired_business01")
    if database not in allowed:
        raise ValueError("Use the isolated Lantern financing restore")
    checks = []
    with psycopg.connect(dbname=database) as db:
        db.execute("SET LOCAL statement_timeout='40s'")
        db.execute("INSERT INTO webos_files.released_app VALUES('cap-table') ON CONFLICT DO NOTHING")
        db.execute("INSERT INTO webos_teams.registered_access VALUES(true) ON CONFLICT DO NOTHING")
        epochs = db.execute("SELECT t.epoch,a.epoch FROM webos_files.tree_authority t "
                            "CROSS JOIN webos_files.admission_authority a").fetchone()

        def one(statement, *params):
            return db.execute(statement, params).fetchone()[0]

        def check(label, result):
            assert result, label
            checks.append(label)

        def deny(label, operation):
            try:
                with db.transaction():
                    operation()
            except psycopg.errors.InsufficientPrivilege:
                checks.append(label)
            else:
                raise AssertionError(label)

        def session(subject):
            session_id, x, y = str(uuid4()), secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            assert db.execute("""INSERT INTO webos_identity.registered_session
                       SELECT %s,%s,subject,generation,%s,%s,%s FROM webos_identity.account
                       WHERE subject=%s AND NOT disabled""",
                       (secrets.token_urlsafe(32), session_id, int(time.time()) + 600, x, y, subject)).rowcount == 1
            return subject, session_id, x, y, *map(str, epochs)

        @contextmanager
        def signed(actor, ready=True):
            with db.transaction():
                db.execute("SET LOCAL ROLE webos_live_files")
                for key, value in zip(("subject", "session", "key_x", "key_y", "tree_epoch", "admission_epoch"), actor, strict=True):
                    one("SELECT set_config(%s,%s,true)", "webos_files." + key, value)
                assert db.execute("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone() == (False, False)
                if ready and one("SELECT webos_files.open_home()") == "pending":
                    one("SELECT webos_files.finish_tree_home(ARRAY['Documents'])")
                yield
                db.execute("RESET ROLE")

        manager = session(fixture["owner"])
        finance = session(fixture["roles"]["finance"])
        employee = session(fixture["roles"]["employee"])
        investor = session(fixture["roles"]["investor"])
        business, project, issuer = (fixture[k] for k in ("business", "project", "issuer"))
        lens = business, project, issuer
        item, token, digest = (accepted[k] for k in ("id", "acceptedRevision", "sha256"))

        def funding():
            return one("SELECT webos_cap_table.finance_history(%s,%s,%s)", *lens)

        def issuer_read(role):
            return one("SELECT webos_cap_table.scoped_issuer(%s,%s,%s,%s)", *lens, role)

        def listing(role):
            choices = one("SELECT webos_cap_table.my_issuer_roles()")
            return [row for row in choices if (row["business"],row["project"],row["issuer"],row["role"]) == (*lens,role)]

        with signed(manager):
            initial = one("SELECT body FROM webos_cap_table.open_project(%s,%s)", item, token)
            check("The owner starts on the accepted Lantern closing bytes", sha256(initial).hexdigest() == digest)
        with signed(finance):
            history = funding()
            finance_view = issuer_read("finance")
            check("Finance sees the original issuance, the reversal and the replacement",
                  len(history) == 2 and sum(row["reversalEvent"] is not None for row in history) == 1
                  and listing("finance") and finance_view["revision"] == token)
        with signed(employee):
            holdings = issuer_read("employee")
            check("Employee sees their existing 800-share scope", listing("employee") and holdings["revision"] == token
                  and any(str(row["quantity"]) == "800" for row in holdings["securities"]))
        check("The owner has exactly 10,000 available credits before the simulated prior service",
              one("SELECT sum(balance-held) FROM webos_ledger.wallets WHERE subject=%s", manager[0]) == 10000)
        charge = str(uuid4())
        one("SELECT webos_ledger.reserve_charge(%s,%s,9801,'Synthetic prior service')", charge, manager[0])
        one("SELECT webos_ledger.finish_charge(%s,%s,'posted')", charge, manager[0])
        due = one("UPDATE webos_credit.account_lifetime SET paid_through="
                  "floor(extract(epoch FROM clock_timestamp()))-60 WHERE subject=%s RETURNING paid_through", manager[0])
        db.execute("SET LOCAL ROLE webos_live_renewal")
        assert db.execute("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone() == (False, False)
        outcome = one("SELECT webos_credit.process_due(%s,%s)", manager[0], due)
        db.execute("RESET ROLE")
        check("The restricted worker retires only the exhausted owner", outcome == "retiring")
        with signed(manager, ready=False):
            deny("The old owner session cannot open the project after retirement",
                 lambda: one("SELECT body FROM webos_cap_table.open_project(%s,%s)", item, token))
        if cleanup:
            db.execute("SET LOCAL ROLE webos_live_renewal")
            result=one("SELECT webos_credit.purge_retired_files(%s)",manager[0])
            db.execute("RESET ROLE")
            check("The captured Lantern projects complete retirement without deferrals",result['deferred']==0)
            check("The conflicting Lantern draft is gone from the catalog and the domain relations",not one('''
                  SELECT EXISTS(SELECT FROM webos_files.item WHERE (subject,id)=(%s,%s))''',
                  manager[0],fixture['draftReceipt']['id']))
            check("The retired owner's Cap Table listing is gone",not one('''
                  SELECT EXISTS(SELECT FROM webos_files.app_project WHERE (subject,id)=(%s,%s))''',manager[0],item))
        else:
            db.execute("DELETE FROM webos_files.app_project WHERE (subject,id)=(%s,%s)", (manager[0], item))
        with signed(finance):
            check("Existing finance projection and signed posting history survive retirement and removal of the catalog entry",
                  listing("finance") and issuer_read("finance") == finance_view and funding() == history)
            deny("Finance cannot use the owner's management command after retirement",
                 lambda: one("SELECT webos_cap_table.manager_funding_history(%s,NULL,%s,%s,%s)", business, item, token, issuer))
            deny("Finance cannot read another issuer on the same archived project",
                 lambda: one("SELECT webos_cap_table.finance_history(%s,%s,'unknown-issuer')", business, project))
        with signed(employee):
            check("Employee's archived holdings are the same projection", listing("employee") and issuer_read("employee") == holdings)
            deny("Employee cannot read archived finance history", funding)
        with signed(investor):
            check("Revoked investor scope is absent from the listing", not listing("investor"))
            deny("Retirement cannot revive the revoked investor scope", lambda: issuer_read("investor"))
        check("The exact accepted revision is reconstructible independently of its former catalog entry",
              one("SELECT webos_files.revision_bytes(subject,id,ordinal) FROM webos_teams.retired_project_entry "
                  "WHERE (business,project)=(%s,%s)", business, project) == initial)
        db.execute("DELETE FROM webos_teams.project_grant WHERE (business,project,subject,command)=(%s,%s,%s,'cap-table.finance')",
                   (business, project, finance[0]))
        with signed(finance):
            check("Removing the grant removes the archived listing", not listing("finance"))
            deny("Removing the grant refuses another history read", funding)
        db.execute("SET CONSTRAINTS ALL IMMEDIATE")
        db.rollback()
    print(json.dumps({"count": len(checks), "checks": checks}), flush=True)
