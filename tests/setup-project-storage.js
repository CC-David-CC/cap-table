import { vi } from 'vitest';

vi.mock('../src/lib/project-storage.js', async (importOriginal) => {
  const projectStorage = await importOriginal();
  return {
    ...projectStorage,
    records: () => globalThis.testProjectStorage?.kv ?? projectStorage.records(),
    documents: () => globalThis.testProjectStorage?.fs ?? projectStorage.documents(),
    user: () => globalThis.testProjectStorage?.auth?.getUser() ?? projectStorage.user(),
  };
});
