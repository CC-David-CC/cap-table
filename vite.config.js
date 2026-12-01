import {defineConfig} from 'vite';
import {readFileSync,readdirSync} from 'node:fs';

export default defineConfig({
  base:'./',publicDir:false,
  plugins:[{name:'cap-table-runtime-assets',generateBundle(){
    for(const path of ['icon-192.png','icon-512.png','icon-512-maskable.png','favicon.ico','manifest.json','issuer-access.mjs',...readdirSync('public/legal').map(n=>'legal/'+n)])
      this.emitFile({type:'asset',fileName:path,source:readFileSync('public/'+path)});
  }}],
  build:{target:'es2022',cssTarget:'safari15',rollupOptions:{input:['index.html','native.html']}},
  test:{environment:'node',setupFiles:['tests/setup-project-storage.js'],include:['tests/**/*.test.js']},
});
