// Build real source components with synthetic backend/peripheral UI only.
const fs = require('node:fs');
const path = require('node:path');
const cp = require('node:child_process');
const crypto = require('node:crypto');
const root = path.resolve(__dirname, '../..');
const platform = path.join(root, 'src/frontend/platform');
const src = path.join(platform, 'src');
const output = path.resolve(process.argv[2] || path.join(root, '.scratch-backup/browser-investigation'));
// Keep the failing pre-fix source immutable after this repair itself is committed.
const baseline = process.argv[3] || '06240ca9581fc5845d5b10ea9ffb0089fc26fe7a';
const vite = path.dirname(require.resolve('vite/package.json', { paths: [platform] }));
const esbuild = require(require.resolve('esbuild', { paths: [vite] }));
fs.mkdirSync(output, { recursive: true });

const peripherals = `
import { createContext } from 'react';
const noop = () => {};
export default function Pass({children}) { return children; }
export const ReactFlowProvider = Pass, TooltipProvider = Pass, SSEProvider = Pass,
DarkProvider = Pass, LocationProvider = Pass, AlertProvider = Pass, TabsProvider = Pass,
TypesProvider = Pass, UndoRedoProvider = Pass;
export const locationContext = createContext({setCurrent:noop,setShowSideBar:noop,setIsStackedOpen:noop});
export const alertContext = createContext({});
export const Toaster = () => null, LoadingIcon = () => null;
export const useToast = () => ({toast:noop}), toast = noop;
`;
const routes = `
import { createBrowserRouter } from 'react-router-dom';
import McpAuthorized from '@/pages/McpAuthorized';
const router = () => createBrowserRouter([{path:'/mcp-authorized',element:<McpAuthorized/>},
{path:'*',element:<div>Other page</div>}]);
export const getAdminRouter=router, getPrivateRouter=router, publicRouter=router();
export const resolveRoutePermissions=()=>[], resolveAdminLandingPath=()=>'/label';
`;
const api = `export async function getUserInfo(){
const r=await fetch('/api/v1/user/info?role='+window.testConfig.role); return r.json(); }
export const logoutApi = async()=>({}), getComponents=async()=>[],
delComponentApi=async()=>({}), overridComponent=async()=>({}), saveComponent=async()=>({});
export const requestInterceptor={}, captureAndAlertRequestErrorHoc=x=>x;
`;
const successCopy = JSON.parse(fs.readFileSync(path.join(platform, 'public/locales/zh-Hans/bs.json'), 'utf8')).mcpAuthorized;
const i18n = `const copy=${JSON.stringify(successCopy)};
export const useTranslation=()=>({t:key=>copy[key.replace('mcpAuthorized.','')]||key});
export default {changeLanguage:()=>{}};`;
const mocked = new Map([
  ['@xyflow/react', peripherals], ['react-i18next', i18n], ['i18next', i18n],
]);
const match = file => path.resolve(file).replaceAll('\\', '/').toLowerCase();
const relativeMocks = new Map();
for (const file of ['contexts/SSEContext','contexts/darkContext','contexts/locationContext',
  'contexts/alertContext','contexts/popUpContext','contexts/tabsContext','contexts/typesContext',
  'contexts/undoRedoContext','components/bs-ui/tooltip','components/bs-ui/toast',
  'components/bs-ui/toast/use-toast','components/bs-icons/loading','alerts/error','alerts/notice','alerts/success']) {
  relativeMocks.set(match(path.join(src,file)),peripherals);
}
for(const file of ['controllers/API','controllers/API/user','controllers/request']) {
  relativeMocks.set(match(path.join(src,file)),api);
}
relativeMocks.set(match(path.join(src,'routes')), routes);
const changed = ['contexts/index.tsx','pages/McpAuthorized/index.tsx'];
const manifest = { sourceHead: cp.execFileSync('git',['-C',root,'rev-parse','HEAD'],{encoding:'utf8'}).trim(),
  baselineSource: baseline,
  changed, mocks: [...relativeMocks.keys()], modes: {
    full: 'actual ContextWrapper + App + UserProvider',
    mounted: 'actual UserProvider + mounted success component; controlled replay of success-page timing',
  } };
manifest.sourceHashes = {};
for (const file of ['App.tsx','contexts/userContext.tsx','contexts/index.tsx',
  'pages/McpAuthorized/index.tsx','pages/McpAuthorized/callback.ts']) {
  const before = cp.execFileSync('git', ['-C',root,'show',baseline+':src/frontend/platform/src/'+file]);
  const after = fs.readFileSync(path.join(src,file));
  // Normalize checkout line endings when comparing the Git blob with Windows files.
  const sha = bytes => crypto.createHash('sha256').update(bytes.toString('utf8').replaceAll('\r\n','\n')).digest('hex');
  manifest.sourceHashes[file] = { old: sha(before), fixed: sha(after) };
}

async function build(revision) {
  const virtual = new Map(); let count=0;
  const entry=`import {createRoot} from 'react-dom/client';
import App from './App'; import ContextWrapper from './contexts';
import {UserProvider} from './contexts/userContext'; import McpAuthorized from './pages/McpAuthorized';
const tree=window.testConfig.mode==='full'?<ContextWrapper><App/></ContextWrapper>
:<UserProvider><McpAuthorized/></UserProvider>;
createRoot(document.getElementById('root')).render(tree);`;
  await esbuild.build({stdin:{contents:entry,resolveDir:src,loader:'tsx'},bundle:true,
    outfile:path.join(output,revision+'.js'),platform:'browser',format:'iife',jsx:'automatic',
    define:{__APP_ENV__:JSON.stringify({BASE_URL:''}),'process.env.NODE_ENV':'"production"'},
    plugins:[{name:'synthetic-backend-and-ui',setup(build){
      build.onResolve({filter:/.*/},args=>{
        let contents=mocked.get(args.path);
        let absolute;
        if(args.path.startsWith('@/')) absolute=path.join(src,args.path.slice(2));
        else if(args.path.startsWith('.')) absolute=path.resolve(args.resolveDir,args.path);
        if(absolute) contents=relativeMocks.get(match(absolute))||contents;
        if(/\.(css|scss)$/.test(args.path)) contents='';
        if(contents!==undefined){const key='mock-'+count++;virtual.set(key,contents);return {path:key,namespace:'synthetic'};}
        if(args.path.startsWith('@/')) {
          for(const suffix of ['', '.tsx','.ts','/index.tsx','/index.ts']) {
            const candidate=absolute+suffix;
            if(fs.existsSync(candidate)&&fs.statSync(candidate).isFile())return {path:candidate};
          }
        }
      });
      build.onLoad({filter:/.*/,namespace:'synthetic'},args=>({contents:virtual.get(args.path),loader:'tsx',resolveDir:src}));
      build.onLoad({filter:/\.(tsx|ts)$/},args=>{
        const relative=path.relative(src,args.path).replaceAll('\\','/');
        if(revision==='old'&&changed.includes(relative)) {
          const repoPath='src/frontend/platform/src/'+relative;
          return {contents:cp.execFileSync('git',['-C',root,'show',baseline+':'+repoPath],{encoding:'utf8'}),loader:relative.endsWith('tsx')?'tsx':'ts'};
        }
      });
    }}],logLevel:'warning'});
}
(async()=>{await build('old');await build('fixed');
fs.copyFileSync(path.join(src,'pages/McpAuthorized/success.css'),path.join(output,'fixed.css'));
fs.writeFileSync(path.join(output,'source-manifest.json'),JSON.stringify(manifest,null,2));console.log('Built old/fixed real-source browser fixtures');})().catch(e=>{console.error(e);process.exit(1);});
