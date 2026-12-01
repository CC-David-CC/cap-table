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


def replay(database, starter, reference, original):
    if not database.startswith('webos_qa_cap_table'):
        raise ValueError('Use an isolated Cap Table database')
    checks=[]
    with psycopg.connect(dbname=database) as db:
        sql=db.execute
        sql("SET LOCAL statement_timeout='65s'")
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
            sql('INSERT INTO webos_teams.enrolled VALUES(%s)',(subject,))
            for app in previews:
                sql('INSERT INTO webos_files.app_preview VALUES(%s,%s)',(app,subject))
            return subject,sid,x,y,*epochs

        @contextmanager
        def session(identity):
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

        def save(path,document,prior=None):
            body=json.dumps(document,ensure_ascii=False).encode()
            return sql('SELECT * FROM webos_files.accept_transfer(%s,%s,%s,%s,%s)',
                       ([path],prior[2] if prior else None,body,sha256(body).hexdigest(),ref(prior) if prior else None)).fetchone()

        def opened(path,row):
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

        owner=account('cap-table')
        ordinary=account()
        outsider=account('cap-table')
        path='Route financing.captable'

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
            reject('An ordinary account cannot import a project for the restricted app','42501',
                   lambda:save('Unenrolled.captable',starter))
        with session(outsider):
            reject('A known accepted Files revision gives another account no access','WF409',lambda:opened(path,paper))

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
        db.rollback()
    return {'count':len(checks),'checks':checks}
