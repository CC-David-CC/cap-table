import '../src/styles/index.css';
import {store,Store} from '../src/lib/store.js';
import {setCurrency} from '../src/lib/format.js';
import {applyTheme} from '../src/ui/theme.js';
import {mountShell} from '../src/ui/shell.js';
import {initialize,documents,ledgerEntries,replaceFiles} from '../src/lib/project-storage.js';

function refs(backup,restorePoints){
  return [backup,...restorePoints.map(point=>point.data)]
    .flatMap(data=>[...data.securities,...(data.company.valuations || [])])
    .flatMap(record=>record.attachments || []);
}
function stable(value){
  if(Array.isArray(value))return value.map(stable);
  if(value && typeof value==='object')return Object.fromEntries(Object.keys(value).sort().map(k=>[k,stable(value[k])]));
  return value;
}
function dataset(backup){
  const {exportedAt,auditArchive,...records}=backup;
  return JSON.stringify(stable(records));
}
window.prepareWebOSProject=async (doc,identity,attachments)=>{
  if(doc){
    if(doc.backup?.app!=='captable' || doc.backup.version!==1)throw Error('Invalid Cap Table backup.');
    Store.prepareImport(doc.backup);
  }
  initialize(identity,doc?doc.ledger:[]);
  await store.init();
  if(doc){
    if(store.companies.length!==1 || dataset(store.exportAll())!==dataset(doc.backup))
      throw Error('Invalid Cap Table journal or ownership records.');
    replaceFiles(attachments.unpack(refs(doc.backup,store.restorePoints),doc.files));
  }
  return {
    activate(change){
      applyTheme(store.settings.theme || 'system');setCurrency(store.company.currency);
      history.replaceState(null,'',location.pathname+'#/stakeholders');
      mountShell(document.querySelector('#app'));store.addEventListener('change',change);
    },
    snapshot(){
      return store.exportProject(async (backup,restorePoints)=>{
        const ledger=ledgerEntries();
        const files=await attachments.pack(refs(backup,restorePoints),path=>documents().read(path));
        return {backup:structuredClone(backup),ledger,files};
      });
    }
  };
};
