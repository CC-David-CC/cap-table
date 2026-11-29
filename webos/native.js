import '../src/styles/index.css';
import {store,Store} from '../src/lib/store.js';
import {setCurrency} from '../src/lib/format.js';
import {applyTheme} from '../src/ui/theme.js';
import {mountShell} from '../src/ui/shell.js';
import {initialize,documents,ledgerEntries} from '../src/lib/project-storage.js';

function refs(backup){
  return [...backup.securities,...(backup.company.valuations || [])].flatMap(record=>record.attachments || []);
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
  let blobs=new Map();
  if(doc){
    if(doc.backup?.app!=='captable' || doc.backup.version!==1)throw Error('Invalid Cap Table backup.');
    Store.prepareImport(doc.backup);
    blobs=attachments.unpack(refs(doc.backup),doc.files);
  }
  initialize(identity,doc?doc.ledger:[],blobs);
  await store.init();
  if(doc && (store.companies.length!==1 || dataset(store.exportAll())!==dataset(doc.backup)))
    throw Error('Invalid Cap Table journal or ownership records.');
  return {
    activate(change){
      applyTheme(store.settings.theme || 'system');setCurrency(store.company.currency);
      history.replaceState(null,'',location.pathname+'#/stakeholders');
      mountShell(document.querySelector('#app'));store.addEventListener('change',change);
    },
    async snapshot(){
      const backup=await store.exportBackup();
      return {backup,ledger:ledgerEntries(),files:await attachments.pack(refs(backup),path=>documents().read(path))};
    }
  };
};
