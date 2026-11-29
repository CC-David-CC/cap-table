// Each WebOS document gets a separate frame and a fresh journal in memory.
const entries=new Map();
let files=new Map(), owner;
const projectRecords={
  async get(key){return structuredClone(entries.get(key) ?? null);},
  async set(key,value){entries.set(key,structuredClone(value));},
  async del(key){entries.delete(key);},
  async add(key,items){
    const next=[...(entries.get(key) || []),...items];
    entries.set(key,structuredClone(next));return next;
  },
};
const projectFiles={
  async write(path,blob){files.set(path,blob);},
  async read(path){if(!files.has(path))throw Error('Missing document.');return files.get(path);},
  async delete(path){files.delete(path);},
};
export const records=()=>projectRecords;
export const documents=()=>projectFiles;
export const user=()=>Promise.resolve(owner);
export function initialize(identity,ledger,blobs=new Map()){
  if(!Array.isArray(ledger) || ledger.some(pair=>!Array.isArray(pair)||pair.length!==2||typeof pair[0]!=='string'||!pair[0].startsWith('captable:')))
    throw Error('Invalid Cap Table journal.');
  entries.clear();
  for(const [key,value] of ledger){if(entries.has(key))throw Error('Duplicate journal entry.');entries.set(key,value);}
  files=blobs;owner={username:identity.displayName,uuid:identity.owner};
}
export function replaceFiles(blobs){files=blobs;}
export const ledgerEntries=()=>structuredClone([...entries]);
