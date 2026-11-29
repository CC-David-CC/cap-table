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
const PORTFOLIO_FORMAT='captable-portfolio';

function validateBackups(doc,companies){
  if(doc.format!==PORTFOLIO_FORMAT){
    if(companies.length!==1 || doc.backup?.app!=='captable' || doc.backup.version!==1)
      throw Error('Invalid Cap Table backup.');
    Store.prepareImport(doc.backup);
    if(dataset(companies[0].backup)!==dataset(doc.backup))
      throw Error('Invalid Cap Table journal or ownership records.');
    return;
  }
  if(!Array.isArray(doc.companies) || doc.companies.length!==companies.length || doc.activeCompanyId!==store.activeCompanyId)
    throw Error('Invalid Cap Table company portfolio.');
  const incoming=new Map(doc.companies.map(entry=>[entry?.id,entry?.backup]));
  for(const company of companies){
    const backup=incoming.get(company.id);
    if(backup?.app!=='captable' || backup.version!==1)
      throw Error('Invalid Cap Table company backup.');
    Store.prepareImport(backup);
    if(dataset(company.backup)!==dataset(backup))
      throw Error('Invalid Cap Table journal or ownership records.');
  }
}

const portfolioRefs=companies=>companies.flatMap(company=>refs(company.backup,company.restorePoints));

window.prepareWebOSProject=async (doc,identity,attachments)=>{
  initialize(identity,doc?doc.ledger:[]);
  await store.init();
  if(doc){
    const companies=await store.projectCompanies();
    validateBackups(doc,companies);
    replaceFiles(attachments.unpack(portfolioRefs(companies),doc.files));
  }
  return {
    activate(change){
      applyTheme(store.settings.theme || 'system');setCurrency(store.company.currency);
      history.replaceState(null,'',location.pathname+'#/stakeholders');
      mountShell(document.querySelector('#app'));store.addEventListener('change',change);
    },
    snapshot(){
      return store.exportProject(async (companies,activeCompanyId)=>{
        const ledger=ledgerEntries();
        const files=await attachments.pack(portfolioRefs(companies),path=>documents().read(path));
        if(companies.length===1)return {backup:structuredClone(companies[0].backup),ledger,files};
        const backups=companies.map(({id,backup})=>({id,backup}));
        return {format:PORTFOLIO_FORMAT,companies:structuredClone(backups),activeCompanyId,ledger,files};
      });
    }
  };
};
