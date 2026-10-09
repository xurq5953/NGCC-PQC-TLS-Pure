// Private Vite harness: retain the project's original config and router plugin.
import { createServer } from 'vite';

const server = await createServer({
  mode: 'test',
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
