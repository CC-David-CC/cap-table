import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { JSDOM } from 'jsdom';
import { store } from '../src/lib/store.js';
import { projectBackend } from './helpers/project-kv.js';

let dom;
let settingsView;
beforeEach(async () => {
  dom = new JSDOM('<div id="app"></div>', { url: 'http://localhost/#/settings', pretendToBeVisual: true });
  for (const name of ['window', 'document', 'location', 'Node', 'Element', 'HTMLElement', 'HTMLInputElement', 'requestAnimationFrame', 'matchMedia']) {
    vi.stubGlobal(name, dom.window[name]);
  }
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  // After the globals: theme.js subscribes to matchMedia as it loads.
  ({ settingsView } = await import('../src/views/settings.js'));
  projectBackend().install();
  await store.init();
  await store.updateCompany({ name: 'Acme' });
  await store.addStakeholder({ name: 'Ada', kind: 'founder' });
});
afterEach(async () => {
  for (const sheet of [...document.querySelectorAll('.modal-root:not(.closing)')].reverse()) {
    sheet.querySelector('button[aria-label="Close"]')?.click();
  }
  await vi.waitFor(() => expect(document.querySelectorAll('.modal-root')).toHaveLength(0));
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  dom.window.close();
});

const dialog = () => [...document.querySelectorAll('.modal-root:not(.closing)')].at(-1);
const button = (root, label) => [...root.querySelectorAll('button')].find((b) => b.textContent.trim() === label);

describe('restoring a point', () => {
  const openRestorePoints = () => {
    document.getElementById('app').replaceChildren(settingsView());
    button(document, 'Restore points').click();
    return dialog();
  };
  const confirmMessage = async (sheet) => {
    [...sheet.querySelectorAll('button')].find((b) => /^Restore the point from/.test(b.getAttribute('aria-label') || '')).click();
    await vi.waitFor(() => expect(dialog()?.querySelector('.modal-title')?.textContent).toMatch(/^Restore /));
    return dialog().querySelector('.confirm-message').textContent;
  };

  it('promises a restore point of the current state only when one will be taken', async () => {
    await store.wipeAll();
    expect(store.hasData).toBe(false);
    // Asked from an empty company, the usual moment: right after a wipe.
    expect(await confirmMessage(openRestorePoints())).not.toContain('taken first');
    dialog().querySelector('button[aria-label="Close"]').click();
    await vi.waitFor(() => expect(document.querySelectorAll('.modal-root:not(.closing)')).toHaveLength(1));
    await store.addStakeholder({ name: 'Bo', kind: 'employee' });
    expect(await confirmMessage(openRestorePoints())).toContain('A restore point of the current state is taken first, so this is itself reversible.');
  });
});
