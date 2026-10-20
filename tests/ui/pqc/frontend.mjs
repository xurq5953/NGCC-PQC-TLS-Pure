// Private Vite harness: retain the project's original config and router plugin.
import { createServer } from 'vite';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const iconPrefixes = new Set(['ant-design','carbon','heroicons','ic','line-md','majesticons','material-symbols','mdi','ph']);
if (require('@iconify/json/package.json').version !== '2.2.472') throw new Error('Locked Iconify collection version differs');

const server = await createServer({
  mode: 'test',
  plugins: [{name:'pqc-locked-local-icons',configureServer(instance) {
    instance.middlewares.use((req,res,next)=>{
      const pathname = new URL(req.url,'http://127.0.0.1:20527').pathname;
      const match = /^\/iconify\/([a-z0-9-]+)\.json$/.exec(pathname);
      if (!match || !iconPrefixes.has(match[1])) return next();
      res.setHeader('Content-Type','application/json; charset=utf-8');
      res.end(JSON.stringify(require(`@iconify/json/json/${match[1]}.json`)));
    });
  }}],
  server: { host: '127.0.0.1', port: 20527, strictPort: true, open: false }
});
await server.listen();
console.log(JSON.stringify({ status: 'P08_FRONTEND_LISTENING', origin: 'http://127.0.0.1:20527' }));

let stopping = false;
async function stop() {
  if (stopping) return;
  stopping = true;
  await server.close();
  process.exit(0);
}
process.on('SIGTERM', stop);
process.on('SIGINT', stop);
