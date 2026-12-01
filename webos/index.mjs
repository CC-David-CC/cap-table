import {mountBinaryStudio} from './binary-studio.mjs';
import manifest from './app.json' with {type:'json'};

export function mount(host) {
  const view = mountBinaryStudio(host, {
    name:manifest.name, extension:manifest.extension, openExtensions:[manifest.extension],
    browserSession:true, scopedStorage:true,
  });
  if (host.session().public.kind !== 'registered') return view;
  const controller = new AbortController();
  const dispose = view.dispose;
  view.dispose = () => { controller.abort(); dispose(); };
  view.ready.then(async () => {
    const context = await host.storage.workspaceFileContext();
    if (!context.valid() || controller.signal.aborted) return;
    const {installIssuerAccess} = await import('./native/issuer-access.mjs');
    if (context.valid() && !controller.signal.aborted) installIssuerAccess(view,context,controller.signal);
  }).catch(error => {
    if (!controller.signal.aborted && ![403,404].includes(error.status)) console.warn('Issuer access unavailable.',error.message);
  });
  return view;
}
