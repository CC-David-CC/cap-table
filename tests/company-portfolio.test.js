import { expect, it } from 'vitest';
import { Store } from '../src/lib/store.js';
import { dbAsOf, sharesOutstanding } from '../src/lib/captable.js';
import { todayISO } from '../src/lib/util.js';
import { projectBackend } from './helpers/project-kv.js';

it('reads separate issuers at one write boundary without switching the loaded company', async () => {
  projectBackend().install();
  const store = new Store();
  await store.init();
  const west = store.activeCompanyId;
  await store.updateCompany({ name: 'West', timeZone: 'America/Los_Angeles', currency: 'USD' });
  const common = await store.addClass({ name: 'Common', kind: 'common' });
  const founder = await store.addStakeholder({ name: 'West Founder' });
  await store.addSecurity({ kind: 'shares', stakeholderId: founder.id, classId: common.id, quantity: 1250,
    date: '2026-10-02', pricePerShare: 1 });
  await expect(store.updateCompany({ currency: 'JPY' })).rejects.toThrow('Choose the company currency');

  const east = await store.createCompany('East');
  await store.updateCompany({ name: 'East', timeZone: 'Asia/Tokyo', currency: 'JPY' });
  await store.addStakeholder({ name: 'East Founder' });
  const instant = new Date('2026-10-02T03:00:00Z');
  expect(store.today(instant)).toBe('2026-10-02');
  const projects = await store.exportProject((companies, active) => ({ companies, active }));
  expect(projects.active).toBe(east.id);
  expect(projects.companies.map(c => [c.id, c.backup.company.currency, c.backup.stakeholders[0].name])).toEqual([
    [west, 'USD', 'West Founder'], [east.id, 'JPY', 'East Founder'],
  ]);
  const westData = projects.companies[0].backup;
  expect(sharesOutstanding(dbAsOf(westData, todayISO(westData.company.timeZone, instant)).securities)).toBe(0);
  expect(store.activeCompanyId).toBe(east.id);
  expect(store.stakeholders.map(h => h.name)).toEqual(['East Founder']);
});
