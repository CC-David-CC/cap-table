function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function field(label, control) {
  const node = element('label', label + ' ');
  node.style.display = 'block';
  node.append(control);
  return node;
}

function input(name, type = 'text', limit) {
  const node = element('input');
  node.name = name;
  node.type = type;
  node.required = true;
  node.autocomplete = 'off';
  if (limit) node.maxLength = limit;
  return node;
}

function select(name, rows) {
  const node = element('select');
  node.name = name;
  node.append(...rows.map(({id,name:label}) => new Option(label || id,id)));
  return node;
}

function money(currency, hundredths) {
  const units = BigInt(hundredths), whole = units / 100n, fraction = units % 100n;
  return currency + ' ' + whole.toLocaleString('en') + (currency === 'JPY' ? '' : '.' + String(fraction).padStart(2,'0'));
}

export function installIssuerAccess(studio, context, signal, accountingStore) {
  const launch = element('button', 'Issuer access');
  launch.type = 'button';
  studio.element.querySelector('.binary-studio-tools').append(launch);
  launch.addEventListener('click', open, {signal});

  function open() {
    if (studio.element.querySelector('.cap-table-issuer-access')) return;
    const dialog = element('dialog'), body = element('section'), status = element('p');
    const personal = element('div'), management = element('div');
    const close = element('button', 'Close');
    dialog.className = 'cap-table-issuer-access';
    dialog.setAttribute('aria-label', 'Issuer access');
    dialog.style.cssText = 'width:min(38rem,90vw);max-height:85dvh;overflow:auto;overflow-wrap:anywhere';
    status.setAttribute('role', 'status');
    body.append(personal, management);
    dialog.append(element('h2','Issuer access'), element('p','Your WebOS account ID is ' + context.owner), body, status, close);
    studio.element.append(dialog);
    dialog.showModal();
    const end = () => dialog.close();
    close.onclick = end;
    signal.addEventListener('abort', end, {once:true});
    dialog.addEventListener('close', () => {
      signal.removeEventListener('abort', end);
      dialog.remove();
      if (!signal.aborted) launch.focus();
    }, {once:true});

    let busy = false, managed, issuer;

    function current() {
      if (signal.aborted || !context.valid() || !dialog.open) throw new DOMException('Session ended','AbortError');
    }

    async function request(operation, fields = {}) {
      current();
      const value = await context.files.request(operation, {resource:'cap-table', ...fields});
      current();
      return value;
    }

    async function run(work) {
      if (busy || !dialog.open) return;
      busy = true;
      body.inert = true;
      status.textContent = '';
      try { await work(); }
      catch (error) {
        if (dialog.open && error.name !== 'AbortError') {
          status.textContent = error.status === 403 ? 'Access refused for this business or issuer.' : error.message;
        }
      } finally {
        busy = false;
        body.inert = false;
      }
    }

    function button(label, work) {
      const node = element('button', label);
      node.type = 'button';
      node.onclick = () => void run(work);
      return node;
    }

    function form(label, controls, work) {
      const node = element('form'), submit = element('button',label);
      submit.type = 'submit';
      node.append(...controls,submit);
      node.onsubmit = event => { event.preventDefault(); void run(work); };
      return node;
    }

    function savedProject() {
      const file = studio.inspect();
      if (!managed || file.dirty || !(file.project || file.path) || !file.acceptedRevision) return null;
      const target = file.project ? {item:file.project} : {path:file.path};
      return {business:managed,...target,revision:file.acceptedRevision};
    }

    function approvalsList(approvals, reverse) {
      const list = element('ul');
      for (const receipt of approvals) {
        const row = element('li');
        row.append(element('p',money(receipt.currency,receipt.hundredths) + ' · ' + receipt.date + ' · ' + receipt.certificate));
        row.append(element('p','Approved by ' + receipt.actor + ' · Source revision ' + receipt.sourceRevision));
        if (receipt.corrects) row.append(element('p','Corrects approval ' + receipt.corrects));
        row.append(element('p',receipt.accountingRevision ? 'Accounting revision ' + receipt.accountingRevision
          : 'Accounting pending' + (receipt.issue ? ' · ' + receipt.issue : '')));
        if (receipt.reversalEvent) row.append(element('p','Reversed · ' + receipt.reversalReason +
          (receipt.reversalRevision ? ' · Accounting revision ' + receipt.reversalRevision : ' · Accounting pending')));
        else if (reverse) row.append(button('Prepare reversal', async () => reverse(row,receipt)));
        list.append(row);
      }
      return list;
    }

    async function showPersonal() {
      const {roles} = await request('issuer-roles');
      personal.replaceChildren(element('h3','Shared issuer views'));
      if (!roles.length) {
        personal.append(element('p','You have no shared issuer views.'));
        return;
      }
      const view = element('div');
      view.className = 'cap-table-shared-view';
      for (const scope of roles) {
        personal.append(button(scope.name + ' · ' + scope.issuer + ' · ' + scope.role, async () => {
          const {business,project,issuer:issued,role} = scope;
          const info = await request('issuer-view',{business,project,issuer:issued,role});
          view.replaceChildren(element('h4',info.name || issued),element('p',info.currency + ' · Revision ' + info.revision));
          const securities = element('ul');
          for (const s of info.securities) {
            const terms = role==='employee' && s.vestingMonths ? s.vestingMonths + ' months vesting' : undefined;
            securities.append(element('li',[s.label || s.id,s.kind,s.quantity,s.date,s.unitPrice,s.closedAt,terms].filter(v=>v!==undefined).join(' · ')));
          }
          view.append(securities);
          if (role === 'finance') {
            const {approvals} = await request('finance-history',{business,project,issuer:issued});
            view.append(element('h4','Financing approvals'),approvalsList(approvals));
          }
        }));
      }
      personal.append(view);
    }

    async function showManager() {
      const {businesses} = await request('team-list');
      const teams = businesses.filter(b=>b.role==='manager');
      const businessName = input('business-name','text',120);
      const newBusiness = form('Create business',[field('Business name',businessName)], async () => {
        const created = await request('team-create',{business:crypto.randomUUID(),name:businessName.value.trim()});
        managed = created.business;
        await showManager();
        status.textContent = 'Business created.';
      });
      management.replaceChildren();
      if (!teams.length) { management.append(newBusiness); return; }
      if (!teams.some(b=>b.id===managed)) managed = teams[0].id;
      const table = select('business',teams);
      table.value = managed;
      table.onchange = () => void run(async () => { managed = table.value; issuer = undefined; await showManager(); });
      const account = input('viewer','text',41);
      management.append(element('h3','Manage issuer access'),field('Business',table),field('WebOS account ID',account),
        button('Add business member', async () => {
          const membership=await request('team-member',{business:managed,worker:account.value.trim(),active:true});
          status.textContent = membership.invited ? 'Invitation sent. The worker can accept in My businesses.' : 'Membership confirmed.';
        }),
        button('Remove business member', async () => {
          const worker = account.value.trim();
          const prompt = element('p','Remove this account and its business grants? ');
          prompt.append(button('Confirm removal', async () => {
            await request('team-member',{business:managed,worker,active:false});
            await showManager();
            status.textContent = 'Membership removed.';
          }),button('Cancel',async ()=>prompt.remove()));
          account.after(prompt);
        }),newBusiness);

      const target = savedProject();
      if (!target) {
        management.append(element('p','Save or reopen the Cap Table project to manage an issuer.'));
        return;
      }
      const {issuers,grants} = await request('issuer-options',target);
      const chooser = select('issuer',issuers);
      const selected = issuers.find(i=>i.id===issuer) || issuers[0];
      if (!selected) return;
      issuer = selected.id;
      chooser.value = issuer;
      chooser.onchange = () => void run(async () => { issuer = chooser.value; await showManager(); });
      const scope = select('role',[{id:'finance',name:'Finance review'},{id:'investor',name:'Investor'},{id:'employee',name:'Employee'}]);
      const holder = select('holder',selected.holders);
      holder.disabled = true;
      const holderField = field('Holder',holder);
      holderField.style.display = 'none';
      scope.onchange = () => {
        holder.disabled = scope.value === 'finance';
        holderField.style.display = holder.disabled ? 'none' : 'block';
      };
      const file = {...target,issuer};
      management.append(field('Issuer',chooser),form('Share issuer view',[field('Role',scope),holderField],async () => {
        await request('issuer-share',{...file,viewer:account.value.trim(),role:scope.value,holder:holder.disabled?'':holder.value,active:true});
        await showManager();
        status.textContent = 'Issuer view shared.';
      }));
      for (const g of grants.filter(g=>g.issuer===issuer)) {
        const row = element('p',[g.viewer,g.role,g.holder].filter(Boolean).join(' · ') + ' ');
        row.append(button('Revoke issuer view',async () => {
          await request('issuer-share',{...file,viewer:g.viewer,role:g.role,holder:g.holder,active:false});
          await showManager();
          status.textContent = 'Issuer view revoked.';
        }));
        management.append(row);
      }
      await financing(management,file,selected.certificates);
    }

    async function financing(container,file,certificates) {
      const pane = element('section'), details = element('div');
      const destination = input('destination','text',255);
      destination.required = false;
      const savedBooks = select('accounting-project',[{id:'',name:'Choose a saved project'}]);
      const editions = new Map();
      let after = null;
      const load = button('List Accounting projects',async () => {
        const result = await accountingStore.list(context.files,after);
        current();
        for (const row of result.projects) {
          editions.set(row.id,row.acceptedRevision);
          savedBooks.add(new Option(row.title,row.id));
        }
        after = result.next;
        load.hidden = after === null;
        load.textContent = 'More Accounting projects';
        if (!editions.size) status.textContent = 'No saved Accounting projects.';
      });
      savedBooks.onchange = () => {destination.value = '';details.replaceChildren();};
      destination.oninput = () => {savedBooks.value = '';details.replaceChildren();};
      pane.append(element('h3','Financing'),form('Load Accounting accounts',[
        field('Saved Accounting project',savedBooks),load,field('Accounting file in My files',destination)],async () => {
        const name = destination.value.trim();
        const project = savedBooks.value;
        if (!project && !name) throw Error('Choose a saved Accounting project or file.');
        const binding = project ? {destinationProject:project,destinationRevision:editions.get(project)}
          : {destination:name,destinationRevision:(await context.files.version(name)).acceptedRevision};
        current();
        const {books} = await request('accounting-options',{...file,...binding});
        details.replaceChildren();
        if (!books.length) { details.append(element('p','Choose an Accounting book in the issuer’s currency.')); return; }
        const book = select('accounting-book',books);
        const bank = select('cash-account',[]), equity = select('equity-account',[]);
        function accounts() {
          const rows = books.find(b=>b.id===book.value).accounts;
          bank.replaceChildren(...rows.filter(a=>a.type==='bank').map(a=>new Option(a.name,a.id)));
          equity.replaceChildren(...rows.filter(a=>a.type==='equity').map(a=>new Option(a.name,a.id)));
        }
        book.onchange = accounts;
        accounts();
        const domain = input('statement-domain','text',120);
        details.append(form('Connect Accounting',[field('Book',book),field('Cash account',bank),field('Equity account',equity),
          field('Bank statement domain',domain)],async () => {
          await request('connect-accounting',{...file,...binding,book:book.value,bank:bank.value,equity:equity.value,referenceDomain:domain.value.trim()});
          status.textContent = 'Accounting connected.';
        }));
      }),details);
      const log = element('div');
      const {approvals} = await request('funding-history',file);
      const pending = certificates.filter(c=>!approvals.some(receipt=>receipt.certificate===c.id && !receipt.reversalEvent));
      pane.append(element('h4','Approval history'));
      if (pending.length) {
        const choices = select('certificate',pending.map(c=>({id:c.id,name:[c.label || c.id,c.quantity,c.date,c.unitPrice].join(' · ')})));
        const bankRef = input('statement-reference','text',120), day = input('cash-date','date');
        const requestId = crypto.randomUUID();
        pane.append(form('Approve capital receipt',[field('Share certificate',choices),field('Bank date',day),field('Statement reference',bankRef)],async () => {
          await request('approve-funding',{...file,certificate:choices.value,requestId,reference:bankRef.value.trim(),date:day.value});
          await showManager();
          status.textContent = 'Capital receipt approved.';
        }));
      }
      pane.append(log,button('Refresh approvals',showManager));
      log.append(approvalsList(approvals, (row,receipt) => {
        if (row.querySelector('form')) return;
        const reason = input('reversal-reason','text',500), day = input('reversal-date','date');
        const requestId = crypto.randomUUID();
        row.append(form('Record linked reversal',[field('Correction date',day),field('Reason',reason)],async () => {
          await request('reverse-funding',{...file,approval:receipt.approval,requestId,date:day.value,reason:reason.value.trim()});
          await showManager();
          status.textContent = 'Linked reversal recorded.';
        }));
      }));
      container.append(pane);
    }

    void run(async () => { await showPersonal(); await showManager(); });
  }
}
