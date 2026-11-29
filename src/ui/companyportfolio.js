import { store } from '../lib/store.js';
import { dbAsOf, fullyDiluted, sharesOutstanding } from '../lib/captable.js';
import { downloadFile, toCSV, todayISO } from '../lib/util.js';
import { shares } from '../lib/format.js';
import { el } from './dom.js';
import { field, flagInvalid } from './bits.js';
import { openModal } from './modal.js';
import { toast } from './toast.js';

export async function openCompanyPortfolio() {
  if (document.querySelector('[role="dialog"][aria-label="Companies"]')) return;
  const content = el('div', { 'aria-busy': true }, 'Loading companies…');
  const modal = openModal({ title: 'Companies', content, wide: true });
  try {
    const companies = await store.projectCompanies();
    if (!content.isConnected) return;
    const now = new Date();
    const rows = companies.map(({ id, label, backup }) => {
      const { company } = backup;
      const date = todayISO(company.timeZone, now);
      const db = dbAsOf(backup, date);
      return { id, name: company.name || label || 'Unnamed company', currency: company.currency,
        jurisdiction: company.jurisdiction, date, outstanding: sharesOutstanding(db.securities),
        diluted: fullyDiluted(db.securities, db.company) };
    });
    const columns = ['Company', 'Jurisdiction', 'Currency', 'Local date', 'Outstanding shares', 'Fully diluted shares'];
    const values = row => [row.name, row.jurisdiction, row.currency, row.date, row.outstanding, row.diluted];
    const status = el('p.field-hint', { role: 'status' });
    let busy = false;
    async function open(id, name) {
      if (busy) return;
      busy = true;
      try {
        if (id) await store.switchCompany(id);
        else await store.createCompany(name);
        modal.close();
        location.hash = id ? '#/stakeholders' : '#/settings';
      } catch (error) {
        status.textContent = error.message;
      } finally {
        busy = false;
      }
    }
    const name = el('input.input', { required: true, maxlength: 120, 'aria-label': 'New company name' });
    const add = el('form.company-add', { onsubmit: event => {
      event.preventDefault();
      if (!name.value.trim()) {
        flagInvalid(name);
        name.focus();
      } else void open(null, name.value.trim());
    } }, field('New company name', name), el('button.btn.btn-primary', { type: 'submit' }, 'Add company'));
    content.replaceChildren(
      el('p.field-hint', {}, 'Each company has its own securities, currency, and local calendar.'),
      el('div.table-wrap', { tabindex: 0, role: 'region', 'aria-label': 'Company ownership totals' },
        el('table.data.company-ownership', { 'aria-label': 'Company ownership summary' },
          el('thead', {}, el('tr', {}, columns.map(title => el('th', { scope: 'col' }, title)))),
        el('tbody', {}, rows.map(row => el('tr', {},
          el('th', { scope: 'row' }, row.id === store.activeCompanyId
            ? el('span', {}, row.name, el('span.small.muted.issuer-current', {}, 'Current'))
            : el('button.btn.btn-ghost', { type: 'button', 'aria-label': `Open ${row.name}`, onclick: () => open(row.id) }, row.name)),
          values(row).slice(1).map(value => el('td', {}, typeof value === 'number' ? shares(value) : value))))))),
      status, add,
      el('button.btn.btn-ghost', { type: 'button', onclick: () => downloadFile(
        'cap-table-companies.csv', toCSV([columns, ...rows.map(values)]), 'text/csv;charset=utf-8') }, 'Export company summary'));
    content.removeAttribute('aria-busy');
  } catch (error) {
    content.removeAttribute('aria-busy');
    content.textContent = 'Could not read the companies in this project.';
    toast(error.message, { icon: 'alert' });
  }
}
