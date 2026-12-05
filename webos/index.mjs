import {createAppProjectStore, mountBinaryStudio} from './binary-studio.mjs';
import manifest from './app.json' with {type:'json'};

const projectStore = createAppProjectStore({resource:manifest.id, name:manifest.name, maxBytes:128*1024*1024});
const accountingStore = createAppProjectStore({resource:'accounting', name:'Accounting', maxBytes:32*1024*1024});

export function mount(host) {
  const view = mountBinaryStudio(host, {
    name:manifest.name, extension:manifest.extension, openExtensions:[manifest.extension],
    browserSession:true, scopedStorage:true, projectStore,
  });
  if (host.session().public.kind !== 'registered') return view;
  const controller = new AbortController();
  const dispose = view.dispose;
  view.dispose = () => { controller.abort(); dispose(); };
  view.ready.then(async () => {
    const context = await host.storage.workspaceFileContext();
    if (!context.valid() || controller.signal.aborted) return;
    const {installIssuerAccess} = await import('./native/issuer-access.mjs');
    if (context.valid() && !controller.signal.aborted) installIssuerAccess(view,context,controller.signal,accountingStore);
    const {installJointVentures} = await import('./joint-ventures.mjs');
    installJointVentures(view,context,controller.signal,manifest.id);
  }).catch(error => {
    if (!controller.signal.aborted && ![403,404].includes(error.status)) console.warn('Issuer access unavailable.',error.message);
  });
  return view;
}
