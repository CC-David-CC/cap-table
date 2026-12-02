"""Cap Table replay through the non-owner WebOS Files database role."""
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import base64
import json
import secrets
import time
from uuid import uuid4

import psycopg


def replay(database, starter, reference, original, accounting, *, catalog=False, registered=False,
           retirement=False, migrations=()):
    retirement_restore=database in ('webos_qa_retired_contract_editions_package01','webos_qa_retired_cap_table_package01')
    release_restore = registered and (retirement_restore or database in (
        'webos_qa_lantern_financing_verified01', 'webos_qa_retired_business01'))
    if not (database.startswith('webos_qa_cap_table') or release_restore):
        raise ValueError('Use an isolated Cap Table database')
    if (retirement and not (retirement_restore and registered)) or (migrations and not retirement):
        raise ValueError('Use the isolated retirement restore for cleanup')
    checks=[]
    items={}
    subject=None
    with psycopg.connect(dbname=database) as db:
        sql=db.execute
        sql("SET LOCAL statement_timeout='65s'")
        if migrations:
            sql('SET LOCAL ROLE webos_live_migrator')
            for migration in migrations:
                sql(migration)
            sql('RESET ROLE')
        epochs=sql('SELECT t.epoch::text,a.epoch::text FROM webos_files.tree_authority t '
                   'CROSS JOIN webos_files.admission_authority a').fetchone()

        def check(label,result):
            assert result,label
            checks.append(label)

        def account(*previews):
            subject,sid='user:'+str(uuid4()),str(uuid4())
            x,y=(secrets.token_urlsafe(32) for _ in range(2))
            sql('INSERT INTO webos_identity.account(subject,username,password_hash,created) VALUES(%s,%s,%s,1)',
                (subject,'qacap'+uuid4().hex[:12],'unusable'))
            sql('INSERT INTO webos_identity.registered_session VALUES(%s,%s,%s,0,%s,%s,%s)',
                (secrets.token_urlsafe(32),sid,subject,int(time.time())+1600,x,y))
            if not registered:
                sql('INSERT INTO webos_teams.enrolled VALUES(%s)',(subject,))
                for app in previews:
                    sql('INSERT INTO webos_files.app_preview VALUES(%s,%s)',(app,subject))
            return subject,sid,x,y,*epochs

        @contextmanager
        def session(identity):
            nonlocal subject
            subject=identity[0]
            with db.transaction():
                sql('SET LOCAL ROLE webos_live_files')
                assert sql('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user').fetchone()==(False,False)
                for key,value in zip(('subject','session','key_x','key_y','tree_epoch','admission_epoch'),identity,strict=True):
                    sql('SELECT set_config(%s,%s,true)',('webos_files.'+key,value))
                if sql('SELECT webos_files.open_home()').fetchone()==('pending',):
                    sql("SELECT webos_files.finish_tree_home(ARRAY['Documents'])")
                yield
                sql('RESET ROLE')

        def ref(row):
            return f'{row[0]}.{row[1]}'

        def scope(path):
            return 'webos_accounting' if path.endswith('.accountingbook') else 'webos_cap_table'

        def normalized(path,row):
            item,title,token,digest,size=row[:5]
            assert title==path and token.startswith(f'{item}.')
            items[subject,path]=item
            return item,int(token.split('.')[1]),digest,size

        def save(path,document,prior=None):
            body=json.dumps(document,ensure_ascii=False).encode()
            if catalog:
                statement=f'SELECT * FROM {scope(path)}.save_project(%s,%s,%s,%s)'
                return normalized(path,sql(statement,(prior[0] if prior else uuid4(),path,ref(prior) if prior else None,body)).fetchone())
            return sql('SELECT * FROM webos_files.accept_transfer(%s,%s,%s,%s,%s)',
                       ([path],prior[2] if prior else None,body,sha256(body).hexdigest(),ref(prior) if prior else None)).fetchone()

        def opened(path,row):
            if catalog:
                binary=sql(f'SELECT * FROM {scope(path)}.open_project(%s,%s)',(row[0],ref(row))).fetchone()[5]
            else:
                binary,=sql('SELECT webos_files.open_generated(%s,%s,%s)',([path],row[0],row[1])).fetchone()
            assert row[2]==sha256(binary).hexdigest() and row[3]==len(binary)
            return json.loads(binary)

        def reject(label,code,operation):
            try:
                with db.transaction():
                    operation()
            except psycopg.Error as error:
                assert error.sqlstate==code,(label,error.sqlstate,str(error))
            else:
                raise AssertionError(label)
            checks.append(label)

        owner=account('cap-table','accounting')
        ordinary=account()
        outsider=account('cap-table')
        path='Route financing.captable'
        if registered:
            if not sql("SELECT 1 FROM webos_files.released_app WHERE app='cap-table'").fetchone():
                with session(ordinary):
                    reject('Cap Table is restricted before registered release','42501',
                           lambda:sql('SELECT * FROM webos_cap_table.list_projects(NULL)'))
            sql("INSERT INTO webos_files.released_app VALUES ('cap-table'),('accounting') ON CONFLICT DO NOTHING")
            sql('INSERT INTO webos_teams.registered_access VALUES (true) ON CONFLICT DO NOTHING')

        def entry(doc,predicate):
            return next(row for row in doc['ledger'] if predicate(row[0]))

        def pack(value):
            return json.dumps(value,ensure_ascii=False,separators=(',',':'))

        def fnv(text):
            def base36(value):
                digits='0123456789abcdefghijklmnopqrstuvwxyz'
                result=''
                while True:
                    value,part=divmod(value,36)
                    result=digits[part]+result
                    if not value:
                        return result
            data=text.encode('utf-16-le')
            content=[int.from_bytes(data[i:i+2],'little') for i in range(0,len(data),2)]
            result=2166136261
            for code in content:
                result=((result^code)*16777619)&0xffffffff
            return base36(len(content))+'.'+base36(result)

        def securities(doc):
            active=json.loads(entry(doc,lambda k:k=='captable:companies:v1')[1])['__captableRevision']
            company=json.loads(entry(doc,lambda k:k==f'captable:companies:v1:revision:{active}:value')[1])['activeId']
            base=f'captable:{company}:securities:v1'
            version=json.loads(entry(doc,lambda k:k==base)[1])['__captableRevision']
            actual=entry(doc,lambda k:k==f'{base}:revision:{version}:value')
            return company,actual

        with session(owner):
            first=save(path,starter)
            check('The independent ZIP starter reconstructs exactly',opened(path,first)==starter)
            if catalog:
                check('The accepted revision is listed in the Cap Table catalog',
                      any(r[2]==ref(first) for r in sql('SELECT * FROM webos_cap_table.list_projects(NULL)').fetchall()))
                reject('Catalog save has no named Files location','WF404',lambda:sql('SELECT webos_files.file_info(%s)',([path],)))
                reject('Catalog metadata projection is private','42501',lambda:sql(
                       'SELECT webos_cap_table.catalog_entry(%s,%s,%s)',(owner[0],first[0],'cap-table/1-json-1')))
            closed=save(path,reference,first)
            check('The issued shares and every original journal entry round trip exactly',opened(path,closed)==reference)
            reject('A stale revision cannot undo the accepted share issue','WF409',lambda:save(path,starter,first))
            bad=deepcopy(reference)
            bad['backup']['securities'][-1]['quantity']=250
            reject('An exported holding cannot disagree with the active journal','22023',lambda:save(path,bad,closed))
            bad=deepcopy(reference)
            bad['backup']['securities'][-1]['stakeholderId']='not-this-issuer'
            _,mirror=securities(bad)
            mirror[1]=pack(bad['backup']['securities'])
            reject('A certificate cannot refer to a different issuer’s holder','22023',lambda:save(path,bad,closed))
            bad=deepcopy(reference)
            bad['app']='accounting'
            reject('A different app cannot use the Cap Table file association','22023',lambda:save(path,bad,closed))
            bad=deepcopy(reference)
            bad['ledger'].append(bad['ledger'][0])
            reject('Duplicate serialized journal keys are refused','22023',lambda:save(path,bad,closed))

            split=deepcopy(reference)
            part=entry(split,lambda k:k.endswith(':blob:part:0'))
            group=part[0].removesuffix(':part:0')
            published=entry(split,lambda k:k==group)
            manifest=json.loads(published[1])
            point=61
            tail=part[1][point:]
            part[1]=part[1][:point]
            split['ledger'].append([group+':part:1',tail])
            published[1]=pack(dict(manifest,parts=2))
            divided=save(path,split,closed)
            check('Native audit can be rebuilt with its original ordered slices',opened(path,divided)==split)
            bad=deepcopy(split)
            bad['ledger'][-1][1]=tail.replace('baseline','other-event',1)
            if bad['ledger'][-1][1]==tail:
                bad['ledger'][-1][1]=' '+tail
            reject('Changed journal slices fail the native SHA-256 manifest','22023',lambda:save(path,bad,divided))
            bad=deepcopy(reference)
            bad['backup']['auditArchive']['events'].pop()
            reject('The mirrored audit export cannot omit an event from the journal','22023',lambda:save(path,bad,divided))

            chunked=deepcopy(split)
            issuer,mirror=securities(chunked)
            chunked['backup']['securities'][0]['label']='Founder document 🧾'
            payload=pack(chunked['backup']['securities'])
            generation=str(uuid4())
            prefix=f'captable:{issuer}:securities:v1:generation:{generation}'
            marker={'__parts':2,'digest':fnv(payload),'generation':generation}
            mirror[1]=pack(marker)
            chunked['ledger']+= [[prefix+':part1',payload[:63]],[prefix+':part2',payload[63:]]]
            chunk_name='Chunked financing copy.captable'
            chunks=save(chunk_name,chunked)
            check('A split collection with a supplementary Unicode character preserves the browser checksum',
                  opened(chunk_name,chunks)==chunked)
            marker['digest']='1.invalid'
            mirror[1]=pack(marker)
            reject('A stale native collection checksum is refused','22023',lambda:save(chunk_name,chunked,chunks))

            attached=deepcopy(split)
            issuer,mirror=securities(attached)
            certificate=attached['backup']['securities'][-1]
            attachment=f'captable-attachments/{issuer}/{certificate["id"]}/capital-authorization.txt'
            certificate['attachments']=[dict(id='signed-authorization-1',name='Capital authorization.txt',path=attachment,
                size=len(original),addedAt=1799409600000)]
            mirror[1]=pack(attached['backup']['securities'])
            attached['files'][attachment]=base64.b64encode(original).decode()
            paper=save(path,attached,divided)
            check('The signed original can be read byte for byte from the generated file',opened(path,paper)==attached)
            bad=deepcopy(attached)
            bad['files'][attachment]=base64.b64encode(b'x'*len(original)).decode()
            reject('A replacement document requires a distinct attachment reference','WF409',lambda:save(path,bad,paper))
            bad=deepcopy(attached)
            del bad['files'][attachment]
            reject('Missing papers cannot be accepted as an otherwise complete project','22023',lambda:save(path,bad,paper))
            check('Failures preserve the accepted generated edition',opened(path,paper)==attached)
            copied=save('Received financing copy.captable',opened(path,paper))
            check('An export reimports with a distinct Files identity',copied[0]!=paper[0] and opened('Received financing copy.captable',copied)==attached)
            reject('The Files runtime role cannot read underlying share or audit nodes','42501',lambda:sql('SELECT * FROM webos_cap_table.node'))

        with session(ordinary):
            if registered:
                working=save('Ordinary financing.captable',starter)
                check('An ordinary registered account can reopen its own book',
                      opened('Ordinary financing.captable',working)==starter)
            else:
                reject('An ordinary account cannot import a project for the restricted app','42501',
                       lambda:save('Unenrolled.captable',starter))
        with session(outsider):
            reject('A known accepted revision gives another account no access','WF404' if catalog else 'WF409',lambda:opened(path,paper))

        def source(path,accepted):
            return (None,accepted[0],ref(accepted)) if catalog else ([path],ref(accepted))

        def command(name,*args):
            placeholders=','.join(['%s']*len(args))
            return sql(f'SELECT webos_cap_table.{name}({placeholders})',args).fetchone()[0]

        with session(owner):
            check('A fresh signed transaction reopens the issued shares and authorization',opened(path,paper)==attached)
        check('One normalized audit node provides both physical slices',sql(
            'SELECT count(*),count(DISTINCT value) FROM webos_cap_table.journal_entry WHERE (subject,item)=(%s,%s) '
            'AND until IS NULL AND key IN (%s,%s)',(owner[0],paper[0],group+':part:0',group+':part:1')).fetchone()==(2,1))
        check('PostgreSQL references the unchanged original blob',sql(
            'SELECT c.bytes FROM webos_cap_table.attachment a JOIN webos_files.content c USING(digest) '
            'WHERE (a.subject,a.item,a.path)=(%s,%s,%s)',(owner[0],paper[0],attachment)).fetchone()==(original,))
        check('The relational database independently reconstructs all 1,000 shares and $2,000 proceeds',sql(
            "SELECT sum((s->>'quantity')::bigint),sum((s->>'quantity')::numeric*(s->>'pricePerShare')::numeric*100) "
            "FROM webos_cap_table.read_envelope(%s,%s,%s) d CROSS JOIN LATERAL jsonb_array_elements(d#>'{backup,securities}') s",
            (owner[0],paper[0],paper[1])).fetchone()==(1000,200000))
        check('The persistent envelope omits the current holdings, holders, classes and the mirrored audit events',
              sql("SELECT NOT (body->'backup') ?| ARRAY['classes','stakeholders','securities'] "
                  "AND NOT (body#>'{backup,auditArchive}')?'events' FROM webos_cap_table.read_shell(%s,%s,%s) body",
                  (owner[0],paper[0],paper[1])).fetchone()==(True,))
        check('No accepted administrative edition has a serialized project blob',sql(
            "SELECT count(*) FROM webos_files.revision r JOIN webos_files.content c USING(digest) "
            "WHERE r.subject=%s AND r.codec='cap-table/1-json-1'",(owner[0],)).fetchone()==(0,))
        if sql("SELECT to_regprocedure('webos_cap_table.my_issuer_roles()') IS NOT NULL").fetchone()[0]:
            finance,investor,employee=(account('cap-table') for _ in range(3))
            business,unrelated=uuid4(),uuid4()
            holder_a,holder_b=(p['id'] for p in reference['backup']['stakeholders'])

            def share(role,scope,holder='',active=True,accepted=paper):
                return command('share_issuer',business,*source(path,accepted),role[0],issuer,scope,holder,active)

            def my_roles():
                return sql('SELECT webos_cap_table.my_issuer_roles()').fetchone()[0]

            def view(mode, selected=issuer, team=business):
                return sql('SELECT webos_cap_table.scoped_issuer(%s,%s,%s,%s)',(team,target,selected,mode)).fetchone()[0]

            with session(owner):
                sql('SELECT webos_teams.create_business(%s,%s)',(business,'Route financing fixture'))
                sql('SELECT webos_teams.create_business(%s,%s)',(unrelated,'Unrelated financing fixture'))
                reject('The manager cannot grant Cap Table access before business membership exists','42501',
                    lambda:share(finance,'finance'))
                for account_role in (finance,investor,employee):
                    sql('SELECT webos_teams.set_worker(%s,%s,true)',(business,account_role[0]))
                reject('The manager cannot share a holder from an invalid issuer','22023',
                    lambda:share(investor,'investor','holder-not-present'))
                reject('A stale manager window cannot bind a grant','WF409',
                    lambda:share(finance,'finance',accepted=closed))
                target=share(finance,'finance')
                check('Investor and employee grants bind the same approved project',
                    share(investor,'investor',holder_b)==share(employee,'employee',holder_a)==target)
                options=command('issuer_options',business,*source(path,paper))
                check('The manager sees issuer and holder choices with three distinct grant scopes',
                    [i['id'] for i in options['issuers']]==[issuer] and len(options['grants'])==3)
            with session(finance):
                data=view('finance')
                check('The finance account sees both share certificates with prices and the accepted revision',
                    data['revision']==ref(paper) and [row['unitPrice'] for row in data['securities']]==[0,10]
                    and set(data)=={'name','currency','revision','securities'})
                reject('A role-only grant cannot read the owner’s backup or attachment blobs','WF404' if catalog else 'WF409',
                    lambda:opened(path,paper))
            with session(investor):
                data=view('investor')
                allowed=[s['id'] for s in reference['backup']['securities'] if s['stakeholderId']==holder_b]
                check('An investor sees only their own issued certificates and the shared issuer',
                    [row['id'] for row in data['securities']]==allowed and all('unitPrice' not in row for row in data['securities'])
                    and my_roles()==[{'business':str(business),'name':'Route financing fixture','project':str(target),'issuer':issuer,'role':'investor'}])
                reject('An investor cannot use the finance view','42501',lambda:view('finance'))
                reject('A known project cannot grant access to a guessed issuer','42501',lambda:view('investor','another-issuer'))
                reject('The same file ID does not grant a role in another business','42501',lambda:view('investor',team=unrelated))
                reject('An investor cannot grant someone else access','42501',lambda:share(employee,'finance'))
            with session(employee):
                data=view('employee')
                allowed=[s['id'] for s in reference['backup']['securities'] if s['stakeholderId']==holder_a]
                check('An employee receives only their own equity view',
                    [row['id'] for row in data['securities']]==allowed)
                reject('An employee cannot open a different party’s investor projection','42501',lambda:view('investor'))
            with session(owner):
                share(investor,'investor',holder_b,False)
                sql('SELECT webos_teams.set_worker(%s,%s,false)',(business,employee[0]))
                sql('SELECT webos_teams.set_worker(%s,%s,true)',(business,employee[0]))
            with session(investor):
                check('Revoking one investor scope clears its role listing',my_roles()==[])
                reject('A revoked investor cannot reopen the projection','42501',lambda:view('investor'))
            with session(employee):
                check('Rejoining does not restore the deleted employee grant',my_roles()==[])
                reject('A removed employee cannot recover the previous projection','42501',lambda:view('employee'))
            with session(finance):
                check('Revoking other roles leaves authorized finance access intact',len(view('finance')['securities'])==2)
        if sql("SELECT to_regprocedure('webos_cap_table.finance_history(uuid,uuid,text)') IS NOT NULL").fetchone()[0]:
            accounting_path='Test route finance.accountingbook'
            cash=next(row['id'] for row in accounting['backup']['collections']['accounts'] if row['name']=='Checking')
            equity=next(row['id'] for row in accounting['backup']['collections']['accounts'] if row['name']=="Owner's Investment")
            cash_day='2027-01-06'
            certificate_id=certificate['id']
            approval_key=uuid4()

            def connect(edition=paper,source_path=path,bank=cash,destination=None):
                return command('connect_accounting',business,*source(source_path,edition),issuer,
                               *source(accounting_path,destination or accounting_first),'@primary',bank,equity,'Route Statement')

            def approve(edition,key=approval_key,cert=certificate_id,bank_reference='ROUTE-12',settled_day=cash_day):
                return command('approve_funding',business,*source(path,edition),issuer,cert,key,bank_reference,settled_day)

            def finance_history():
                return sql('SELECT webos_cap_table.finance_history(%s,%s,%s)',(business,target,issuer)).fetchone()[0]

            def current_file(name):
                if catalog:
                    row=sql(f'SELECT * FROM {scope(name)}.open_project(%s,NULL)',(items[subject,name],)).fetchone()
                    return normalized(name,row)
                return sql('SELECT id,ordinal,digest,size FROM webos_files.file_info(%s)',([name],)).fetchone()

            with session(owner):
                accounting_first=save(accounting_path,accounting)
                books=command('accounting_options',business,*source(path,paper),issuer,*source(accounting_path,accounting_first))
                check('The manager sees only matching Accounting books and permitted cash and equity accounts',
                      len(books)==1 and books[0]['id']=='@primary' and
                      {r['type'] for r in books[0]['accounts']}=={'bank','equity'})
                reject('Accounting must map distinct bank and share capital accounts','22023',lambda:connect(bank=equity))
                if catalog:
                    reject('A foreign Accounting catalog identifier is refused','WF404',lambda:
                           command('accounting_options',business,*source(path,paper),issuer,None,uuid4(),ref(accounting_first)))
                    reject('A stale Accounting catalog revision is refused','WF409',lambda:
                           command('accounting_options',business,*source(path,paper),issuer,None,accounting_first[0],
                                   f'{accounting_first[0]}.2'))
                route_id=connect()
                check('The financing route can be repeated only with the same issuer and accounts',connect()==route_id)
                reject('An exported duplicate cannot become a second posting origin in the business',
                      'WF409',lambda:connect(copied,'Received financing copy.captable'))
                reject('An unpaid founder certificate cannot post cash','22023',
                      lambda:approve(paper,cert=reference['backup']['securities'][0]['id']))
                inaccurate=deepcopy(attached)
                _,mirror=securities(inaccurate)
                inaccurate['backup']['securities'][-1]['pricePerShare']=10.000025
                mirror[1]=pack(inaccurate['backup']['securities'])
                fractional=save(path,inaccurate,paper)
                reject('Cash approvals reject amounts that cannot be recorded to the physical penny','22023',
                      lambda:approve(fractional))
                fixed=save(path,attached,fractional)
            with session(finance):
                check('The finance role reads only its own issuer’s financing history before approval',finance_history()==[])
                reject('The finance reporting grant cannot add accounting entries','42501',lambda:approve(fixed))
            with session(owner):
                reject('A stale financing approval cannot commit to a superseded file','WF409',lambda:approve(paper))
                approved=approve(fixed)
                check('A retry of the same signed capital approval returns the prior receipt',approve(fixed)==approved)
                reject('A second command cannot approve the same current certificate','WF409',lambda:approve(fixed,uuid4()))
                check('The original accounting edition can still reopen while the approved entry is pending',
                      opened(accounting_path,accounting_first)==accounting)
                bad=deepcopy(attached)
                bad['backup']['securities'][-1]['quantity']=199
                _,mirror=securities(bad)
                mirror[1]=pack(bad['backup']['securities'])
                reject('The signed financing basis needs a linked correction before quantity can change','WF409',
                       lambda:save(path,bad,fixed))
                check('The accepted cap table survived the attempted quantity rewrite',opened(path,fixed)==attached)
                advance=sql('SELECT webos_accounting.advance()').fetchone()[0]
                delivery=current_file(accounting_path)
                posted=opened(accounting_path,delivery)['backup']['collections']['txns']
                check('The existing Accounting consumer writes exactly one balanced $2,000 journal',
                      advance==0 and len(posted)==1 and posted[0]['date']==cash_day and
                      [(l['accountId'],l['debit'],l['credit']) for l in posted[0]['lines']]==[(cash,200000,0),(equity,0,200000)])
            with session(finance):
                history,=finance_history()
                check('A finance viewer sees the signed manager, source revision and destination receipt',
                      (history['actor'],history['sourceRevision'],history['accountingRevision'])==(owner[0],ref(fixed),ref(delivery)))
                check('Financing history returns the exact posted hundredths as digits',history['hundredths']=='200000')
            with session(investor):
                reject('A holder grant cannot read a finance approval history','42501',finance_history)
            with session(owner):
                correction=uuid4()
                def reverse(key=correction):
                    return command('reverse_funding',business,*source(path,fixed),issuer,approval_key,key,
                                   '2027-01-10','Reverse the original subscription')
                reversed_receipt=reverse()
                check('A linked reversal is idempotent',reverse()==reversed_receipt)
                reject('The same approval cannot be reversed twice','WF409',lambda:reverse(uuid4()))
                corrected=save(path,bad,fixed)
                check('The revised holdings can be saved after a signed reversal',opened(path,corrected)==bad)
                reject('A replacement cannot precede the Accounting reversal it depends on','WF409',
                       lambda:approve(corrected,uuid4(),bank_reference='ROUTE-12-CORRECTED'))
                replacement=approve(corrected,uuid4(),bank_reference='ROUTE-12-CORRECTED',settled_day='2027-01-10')
                check('The replacement has its own accepted authority and Accounting event',
                      replacement['revision']==ref(corrected) and replacement['event']!=approved['event'])
                for _ in range(3):
                    sql('SELECT webos_accounting.advance()')
                ending=current_file(accounting_path)
                transactions=opened(accounting_path,ending)['backup']['collections']['txns']
                check('The Accounting journal keeps the old deposit, reversal and $1,990 replacement without a duplicate',
                      len(transactions)==3 and sum(next(l['debit']-l['credit'] for l in t['lines'] if l['accountId']==cash)
                        for t in transactions)==199000 and any(t.get('reversalOf')=='webos-'+approved['event'] for t in transactions))
            check('The approved capital and reversal rows reference signed source editions and delivered events',sql(
                'SELECT count(*) FROM webos_cap_table.funding f JOIN webos_exchange.file_revision r ON r.revision=f.source '
                'JOIN webos_accounting.delivery d ON d.event=f.posted WHERE f.route=%s AND f.actor=%s AND r.item=%s',
                (route_id,owner[0],paper[0])).fetchone()==(2,))
            check('Accounting requires the signed reversal before delivering its explicitly linked replacement',sql(
                'SELECT f.corrects::text,p.required::text FROM webos_cap_table.funding f '
                'JOIN webos_accounting.prerequisite p ON p.event=f.posted WHERE f.posted=%s',
                (replacement['event'],)).fetchone()==(str(approval_key),reversed_receipt['event']))
            if retirement:
                with session(finance):
                    accepted_history=finance_history()
                with session(owner):
                    unused=deepcopy(attached)
                    unused['projectId']=str(uuid4())
                    unused_name='Unused capital route.captable'
                    unused_project=save(unused_name,unused)
                    unused_route=connect(unused_project,unused_name,destination=ending)
                    draft_doc=deepcopy(bad)
                    tag='Private cap table draft '+uuid4().hex
                    draft_doc['draftNote']=tag
                    private_original=tag.encode()
                    draft_attachment=f'captable-attachments/{issuer}/{certificate_id}/unsubmitted.txt'
                    draft_doc['backup']['securities'][-1]['attachments'].append(dict(id='unsubmitted',
                        name='Unsubmitted.txt',path=draft_attachment,size=len(private_original),addedAt=1799409600000))
                    _,draft_mirror=securities(draft_doc)
                    draft_mirror[1]=pack(draft_doc['backup']['securities'])
                    draft_doc['files'][draft_attachment]=base64.b64encode(private_original).decode()
                    draft=save(path,draft_doc,corrected)
                    if catalog:
                        archived_edition=save(path,bad,draft)
                    else:
                        # The accounting route still needs its named Files
                        # item even when the last grant is withdrawn.
                        share(finance,'finance',active=False,accepted=draft)
                    reject('Files role cannot call the private Cap Table deleter','42501',lambda:sql(
                        'SELECT webos_cap_table.purge_private_project(%s,%s)',(owner[0],paper[0])))

                retained=[fixed,corrected]+([archived_edition] if catalog else [])
                expected={row[1]:sql('SELECT webos_files.revision_bytes(%s,%s,%s)',
                                     (owner[0],*row[:2])).fetchone()[0] for row in retained}
                charge=str(uuid4())
                sql('SELECT webos_credit.finish_signup(%s)',(owner[0],))
                sql("SELECT webos_ledger.reserve_charge(%s,%s,9801,'Synthetic prior service')",(charge,owner[0]))
                sql("SELECT webos_ledger.finish_charge(%s,%s,'posted')",(charge,owner[0]))
                due, = sql('UPDATE webos_credit.account_lifetime SET paid_through='
                           'floor(extract(epoch FROM clock_timestamp()))-60 WHERE subject=%s RETURNING paid_through',
                           (owner[0],)).fetchone()

                def maintenance(statement,*args):
                    with db.transaction():
                        sql('SET LOCAL ROLE webos_live_renewal')
                        assert sql('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user').fetchone()==(False,False)
                        result, = sql(statement,args).fetchone()
                        sql('RESET ROLE')
                        return result

                retire='SELECT webos_credit.process_due(%s,%s)'
                with db.transaction(force_rollback=True):
                    sql('DELETE FROM webos_accounting.delivery WHERE event=%s',(replacement['event'],))
                    check('A pending capital delivery prevents the Accounting owner from retiring',
                          maintenance(retire,owner[0],due)=='deferred')
                check('The restricted renewal worker retires the owner after delivery',
                      maintenance(retire,owner[0],due)=='retiring')
                sweep='SELECT webos_credit.purge_retired_files(%s)'
                result=maintenance(sweep,owner[0])
                check('Both qualified app stores complete the owner sweep with no deferred project',result['deferred']==0)
                repeated=maintenance(sweep,owner[0])
                check('Repeating the sweep does not delete another project or blob',
                      (repeated['content'],repeated['removed'])==(0,0))
                check('The unused capital route, chart mappings, origin and private project are released',not sql('''
                    SELECT 1 FROM webos_files.item WHERE (subject,id)=(%s,%s)
                    UNION ALL SELECT 1 FROM webos_accounting.route WHERE route=%s
                    UNION ALL SELECT 1 FROM webos_accounting.account_mapping WHERE route=%s
                    UNION ALL SELECT 1 FROM webos_cap_table.financing_origin WHERE (owner_subject,item)=(%s,%s)''',
                    (owner[0],unused_project[0],unused_route,unused_route,owner[0],unused_project[0])).fetchone())
                check('The signed route and business binding survive removal of the owner location',sql('''
                    SELECT r.source_project FROM webos_accounting.route r JOIN webos_teams.project p
                       ON (p.business,p.project)=(r.business,r.source_project) WHERE r.route=%s
                       AND NOT EXISTS(SELECT FROM webos_files.location l WHERE (l.subject,l.id)=(p.owner_subject,p.item))
                       AND NOT EXISTS(SELECT FROM webos_files.app_project a WHERE (a.subject,a.id)=(p.owner_subject,p.item))''',
                    (route_id,)).fetchone()==(target,))
                check('Only signed and explicitly archived Cap Table editions remain',sql(
                    'SELECT ordinal FROM webos_cap_table.edition WHERE (subject,item)=(%s,%s) ORDER BY ordinal',
                    (owner[0],paper[0])).fetchall()==[(n,) for n in sorted(expected)])
                for ordinal,raw in expected.items():
                    assert sql('SELECT webos_files.revision_bytes(%s,%s,%s)',(owner[0],paper[0],ordinal)).fetchone()==(raw,)
                checks.append('Retained Cap Table exports, including original attachments and journal slices, match byte for byte')
                check('The private draft node and original are absent',not sql('''
                    SELECT 1 FROM webos_cap_table.node WHERE (subject,item,primitive)=(%s,%s,%s)
                    UNION ALL SELECT 1 FROM webos_files.content WHERE digest=%s''',
                    (owner[0],paper[0],json.dumps(tag),sha256(private_original).hexdigest())).fetchone())
                with session(finance):
                    if catalog:
                        check('The active finance grant still sees the same signed approvals and reversal',
                              finance_history()==accepted_history and view('finance')['revision']==ref(archived_edition))
                    else:
                        reject('The revoked finance grant cannot reopen a named retained project','42501',finance_history)
                if not catalog:
                    check('The binding preserved for Accounting did not create an issuer archive',not sql(
                        'SELECT FROM webos_teams.retired_project WHERE (business,project)=(%s,%s)',
                        (business,target)).fetchone())
                sql('SET CONSTRAINTS ALL IMMEDIATE')
        db.rollback()
    return {'count':len(checks),'checks':checks}
