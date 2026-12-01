"""Cap Table uses the current WebOS Files revision and explicitly scoped issuer views."""

from datetime import date
import re
from uuid import UUID

from webos_storage.policy import Denied, exact, parts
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


def dispatch(store, principal, request):
    operation = request.get('operation')
    if request.get('resource') != 'cap-table' or not isinstance(operation,str):
        raise Denied('Expected a Cap Table command')
    if operation in TEAMS:
        return dispatch_project(store, principal, request, app='cap-table')
    if operation not in OPERATIONS:
        raise Denied('Unknown Cap Table command')
    exact(request, ['resource','operation',*OPERATIONS[operation]])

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

        file = (business,list(parts(request['path'])),revision(request['revision']))
        if operation == 'issuer-options':
            return db.execute('SELECT webos_cap_table.issuer_options(%s,%s,%s)',file).fetchone()[0]
        if operation == 'issuer-share':
            viewer = request['viewer']
            if not isinstance(viewer,str) or not viewer.startswith('user:') or type(request['active']) is not bool:
                raise Denied('Choose a WebOS account and grant state')
            uuid(viewer[5:])
            scope = role(request['role'])
            holder = '' if scope=='finance' and request['holder']=='' else key(request['holder'])
            project, = db.execute('SELECT webos_cap_table.share_issuer(%s,%s,%s,%s,%s,%s,%s,%s)',
                (*file,viewer,issuer,scope,holder,request['active'])).fetchone()
            return {'project': str(project)}
        if operation == 'funding-history':
            events, = db.execute('SELECT webos_cap_table.manager_funding_history(%s,%s,%s,%s)',(*file,issuer)).fetchone()
            return {'approvals': events}
        if operation == 'accounting-options':
            books, = db.execute('SELECT webos_cap_table.accounting_options(%s,%s,%s,%s,%s,%s)',
                (*file,issuer,list(parts(request['destination'])),revision(request['destinationRevision']))).fetchone()
            return {'books': books}
        if operation == 'connect-accounting':
            book = '@primary' if request['book']=='@primary' else key(request['book'])
            route, = db.execute('SELECT webos_cap_table.connect_accounting(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                (*file,issuer,list(parts(request['destination'])),revision(request['destinationRevision']),
                 book,key(request['bank']),key(request['equity']),text(request['referenceDomain'],120))).fetchone()
            return {'route': str(route)}
        if operation == 'approve-funding':
            return db.execute('SELECT webos_cap_table.approve_funding(%s,%s,%s,%s,%s,%s,%s,%s)',
                (*file,issuer,key(request['certificate']),uuid(request['requestId']),text(request['reference'],120),
                 day(request['date']))).fetchone()[0]
        return db.execute('SELECT webos_cap_table.reverse_funding(%s,%s,%s,%s,%s,%s,%s,%s)',
            (*file,issuer,uuid(request['approval']),uuid(request['requestId']),day(request['date']),
             text(request['reason'],500))).fetchone()[0]
