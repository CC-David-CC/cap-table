"""Cap Table commands use accepted WebOS revisions and scoped issuer views."""

import base64
from datetime import date
import re
from uuid import UUID

from aiohttp import web
import psycopg
from psycopg.types.json import Jsonb

from webos_storage.policy import Denied, exact, integer, parts
from webos_storage.team_projects import dispatch_project


MANAGER = ('business', 'path', 'revision')
SCOPED = ('business', 'project', 'issuer')
OPERATIONS = {
    'issuer-options': MANAGER,
    'issuer-share': (*MANAGER, 'viewer', 'issuer', 'role', 'holder', 'active'),
    'issuer-roles': (),
    'issuer-view': (*SCOPED, 'role'),
    'finance-history': SCOPED,
    'funding-history': (*MANAGER, 'issuer'),
    'accounting-options': (*MANAGER, 'issuer', 'destination', 'destinationRevision'),
    'connect-accounting': (*MANAGER, 'issuer', 'destination', 'destinationRevision', 'book', 'bank', 'equity', 'referenceDomain'),
    'approve-funding': (*MANAGER, 'issuer', 'certificate', 'requestId', 'reference', 'date'),
    'reverse-funding': (*MANAGER, 'issuer', 'approval', 'requestId', 'date', 'reason'),
}
TEAMS = ('team-list', 'team-create', 'team-member')
ROLES = ('finance', 'investor', 'employee')
MAX_PROJECT_BYTES = 128 * 1024 * 1024
PROJECT_FIELDS = {
    'project-list': ('after',),
    'project-open': ('project', 'expectedRevision'),
    'project-save': ('project', 'title', 'expectedRevision', 'data'),
}
JOINT_SOURCE = ('business', 'capItem', 'capRevision', 'contractItem', 'contractRevision', 'issuer')
JOINT_FIELDS = {
    'joint-list': (),
    'joint-details': ('venture',),
    'joint-pdf': ('venture',),
    'joint-options': JOINT_SOURCE,
    'company-capital-history': ('business', 'capItem', 'capRevision', 'issuer'),
    'joint-offer': ('venture', *JOINT_SOURCE, 'terms'),
    'joint-sign': ('venture', 'digest'),
    'joint-resolution': ('venture', 'distribution', 'title', 'amount'),
    'joint-vote': ('venture', 'distribution', 'approve'),
    'joint-attach': ('venture', 'holder', 'distribution', 'reference'),
    'joint-owner-options': ('venture', 'project', 'revision'),
    'joint-owner-link': ('venture', 'project', 'revision', 'mapping'),
    'joint-owner-post': ('venture', 'reference'),
}
JOINT_READS = {'joint-list', 'joint-details', 'joint-pdf', 'joint-options', 'joint-owner-options', 'company-capital-history'}


def uuid(value):
    try:
        if isinstance(value, str) and str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise Denied('Choose an immutable identifier')


def key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', value):
        raise Denied('Choose a project record')
    return value


def revision(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f-]{36}\.[1-9][0-9]{0,18}',value):
        raise Denied('Choose an accepted Files revision')
    uuid(value.split('.')[0])
    return value


def text(value,limit):
    if not isinstance(value,str) or value!=value.strip() or not 1<=len(value)<=limit:
        raise Denied('Expected a value within the allowed length')
    return value


def day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (ValueError,TypeError):
        pass
    raise Denied('Enter the bank date as YYYY-MM-DD')


def role(value):
    if value not in ROLES:
        raise Denied('Choose a Cap Table issuer role')
    return value


def project_receipt(row):
    item, title, accepted, digest, size = row[:5]
    return {'id': str(item), 'title': title, 'acceptedRevision': accepted, 'sha256': digest, 'bytes': size}


def project_request(store, principal, request, operation):
    exact(request, ('resource', 'operation', *PROJECT_FIELDS[operation]))
    if operation == 'project-list':
        after = request['after']
        with store.tree(principal) as db:
            rows = db.execute('SELECT * FROM webos_cap_table.list_projects(%s)',
                              (None if after is None else uuid(after),)).fetchall()
        return {'projects': [project_receipt(row) for row in rows[:64]], 'next': str(rows[63][0]) if len(rows) > 64 else None}
    item, expected = uuid(request['project']), request['expectedRevision']
    if expected is not None:
        revision(expected)
    if operation == 'project-open':
        with store.tree(principal) as db:
            row = db.execute('SELECT * FROM webos_cap_table.open_project(%s,%s)', (item, expected)).fetchone()
        return {**project_receipt(row), 'data': base64.b64encode(row[5]).decode('ascii')}
    title, encoded = text(request['title'],120), request['data']
    if not isinstance(encoded, str) or not 0 < len(encoded) <= 4 * ((MAX_PROJECT_BYTES + 2) // 3):
        raise Denied('Expected a bounded Cap Table project')
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise Denied('Invalid Cap Table project encoding') from None
    with store.mutation(principal) as db:
        row = db.execute('SELECT * FROM webos_cap_table.save_project(%s,%s,%s,%s)', (item, title, expected, data)).fetchone()
    return project_receipt(row)


def selector(request, path_field, item_field):
    if item_field in request:
        return None, uuid(request[item_field])
    return list(parts(request[path_field])), None


def joint_value(request, field):
    value = request[field]
    if field == 'distribution' and value is None and request['operation'] == 'joint-attach':
        return None
    if field in ('venture', 'business', 'capItem', 'contractItem', 'distribution', 'project'):
        return UUID(uuid(value))
    if field in ('capRevision', 'contractRevision', 'revision'):
        chosen = {'capRevision': 'capItem', 'contractRevision': 'contractItem', 'revision': 'project'}[field]
        accepted = revision(value)
        if accepted.split('.')[0] != request[chosen]:
            raise Denied('Open the original accepted project revision')
        return accepted
    if field in ('digest', 'pdf'):
        if isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value):
            return value
        raise Denied('Choose the original signed charter')
    if field == 'person':
        if not isinstance(value, str) or not value.startswith('user:'):
            raise Denied('Choose a named co-owner')
        return 'user:' + uuid(value[5:])
    if field == 'terms':
        fields = ('contract', 'document', 'pdf', 'owners', 'approvalPercent', 'distributionAccount', 'expenseAccount')
        company = isinstance(value, dict) and 'companyBefore' in value
        exact(value, (*fields, 'companyBefore') if company else fields)
        terms = {name: joint_value(value, name) for name in fields if name != 'owners'}
        terms['owners'] = joint_owners(value['owners'], company=company)
        if company:
            terms['companyBefore'] = revision(value['companyBefore'])
        return Jsonb(terms)
    if field == 'mapping':
        fields = ('book', 'wallet', 'investment', 'income', 'expense')
        exact(value, fields)
        return Jsonb({name: (value[name] if name == 'book' and value[name] == '@primary' else key(value[name]))
                      for name in fields})
    if field == 'approvalPercent':
        return integer(value, 1, 100)
    if field == 'votes':
        return integer(value, 1, 1_000_000)
    if field == 'amount':
        return integer(value, 1, 90_071_992_547_409)
    if field == 'approve':
        if type(value) is not bool:
            raise Denied('Choose approval or rejection')
        return value
    if field == 'title':
        return text(value, 120)
    if field == 'reference':
        if isinstance(value, str) and re.fullmatch(r'transfer:[a-f0-9]{64}', value):
            return value
        raise Denied('Paste the signed transfer reference from Ledger')
    return key(value)


def joint_owners(value, *, company):
    if not isinstance(value, list) or not 2 <= len(value) <= 100:
        raise Denied('Choose between two and one hundred named shareholders')
    address = 'username' if company else 'person'
    rows = []
    for owner in value:
        exact(owner, (address, 'certificate', 'votes'))
        if company:
            username = owner['username']
            if not isinstance(username, str) or not re.fullmatch(r'[a-z][a-z0-9]{2,27}', username):
                raise Denied('Enter the shareholder’s registered WebOS username')
        else:
            username = joint_value(owner, 'person')
        rows.append({address: username, 'certificate': joint_value(owner, 'certificate'), 'votes': joint_value(owner, 'votes')})
    return rows


def joint_request(store, principal, request, operation):
    if principal.kind != 'registered':
        raise Denied('Sign in for joint ventures')
    fields = JOINT_FIELDS[operation]
    exact(request, ('resource', 'operation', *fields))
    args = tuple(joint_value(request, field) for field in fields)
    placeholders = ','.join('%s' for _ in args)
    command = operation.replace('-', '_')
    transaction = store.tree if operation in JOINT_READS else store.mutation
    try:
        with transaction(principal) as db:
            result, = db.execute(f'SELECT webos_cap_table.{command}({placeholders})', args).fetchone()
    except psycopg.errors.InsufficientPrivilege as error:
        raise web.HTTPForbidden(text=error.diag.message_primary) from error
    if operation in ('joint-attach', 'joint-owner-post') and store.on_project_activity:
        store.on_project_activity(principal)
    return result


def dispatch(store, principal, request):
    operation = request.get('operation')
    if request.get('resource') != 'cap-table' or not isinstance(operation,str):
        raise Denied('Expected a Cap Table command')
    if operation in JOINT_FIELDS:
        return joint_request(store, principal, request, operation)
    if operation in TEAMS:
        return dispatch_project(store, principal, request, app='cap-table')
    if operation in PROJECT_FIELDS:
        return project_request(store, principal, request, operation)
    if operation not in OPERATIONS:
        raise Denied('Unknown Cap Table command')
    fields = {'path': 'item', 'destination': 'destinationProject'}
    exact(request, ('resource', 'operation', *(fields[f] if fields.get(f) in request else f for f in OPERATIONS[operation])))

    with store.tree(principal) as db:
        if operation == 'issuer-roles':
            rows, = db.execute('SELECT webos_cap_table.my_issuer_roles()').fetchone()
            return {'roles': rows}
        business = uuid(request['business'])
        issuer = key(request['issuer']) if 'issuer' in request else None
        if operation == 'issuer-view':
            return db.execute('SELECT webos_cap_table.scoped_issuer(%s,%s,%s,%s)',
                (business,uuid(request['project']),issuer,role(request['role']))).fetchone()[0]
        if operation == 'finance-history':
            events, = db.execute('SELECT webos_cap_table.finance_history(%s,%s,%s)',
                (business,uuid(request['project']),issuer)).fetchone()
            return {'approvals': events}

        file = (business,*selector(request,'path','item'),revision(request['revision']))
        if operation == 'issuer-options':
            return db.execute('SELECT webos_cap_table.issuer_options(%s,%s,%s,%s)',file).fetchone()[0]
        if operation == 'issuer-share':
            viewer = request['viewer']
            if not isinstance(viewer,str) or not viewer.startswith('user:') or type(request['active']) is not bool:
                raise Denied('Choose a WebOS account and grant state')
            uuid(viewer[5:])
            scope = role(request['role'])
            holder = '' if scope=='finance' and request['holder']=='' else key(request['holder'])
            project, = db.execute('SELECT webos_cap_table.share_issuer(%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                (*file,viewer,issuer,scope,holder,request['active'])).fetchone()
            return {'project': str(project)}
        if operation == 'funding-history':
            events, = db.execute('SELECT webos_cap_table.manager_funding_history(%s,%s,%s,%s,%s)',(*file,issuer)).fetchone()
            return {'approvals': events}
        if operation == 'accounting-options':
            books, = db.execute('SELECT webos_cap_table.accounting_options(%s,%s,%s,%s,%s,%s,%s,%s)',
                (*file,issuer,*selector(request,'destination','destinationProject'),revision(request['destinationRevision']))).fetchone()
            return {'books': books}
        if operation == 'connect-accounting':
            book = '@primary' if request['book']=='@primary' else key(request['book'])
            route, = db.execute('SELECT webos_cap_table.connect_accounting(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                (*file,issuer,*selector(request,'destination','destinationProject'),revision(request['destinationRevision']),
                 book,key(request['bank']),key(request['equity']),text(request['referenceDomain'],120))).fetchone()
            return {'route': str(route)}
        if operation == 'approve-funding':
            return db.execute('SELECT webos_cap_table.approve_funding(%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                (*file,issuer,key(request['certificate']),uuid(request['requestId']),text(request['reference'],120),
                 day(request['date']))).fetchone()[0]
        return db.execute('SELECT webos_cap_table.reverse_funding(%s,%s,%s,%s,%s,%s,%s,%s,%s)',
            (*file,issuer,uuid(request['approval']),uuid(request['requestId']),day(request['date']),
             text(request['reason'],500))).fetchone()[0]
