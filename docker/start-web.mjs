import http from 'node:http'
import { spawn } from 'node:child_process'

// Opt-in adapter for the localhost-only Docker development profile. The published
// port must stay bound to 127.0.0.1; public/tunnel Host names are refused here.
const localProxy = process.env.LOCAL_DOCKER_DEV_PROXY === 'true'
if (localProxy && process.env.ALLOW_DEV_LOGIN !== 'true') {
  throw new Error('Local Docker adapter requires explicit ALLOW_DEV_LOGIN=true')
}
const child = spawn(process.execPath, ['.output/server/index.mjs'], {
  stdio: 'inherit',
  env: localProxy
    ? { ...process.env, HOST: '127.0.0.1', NITRO_HOST: '127.0.0.1', PORT: '3001', NITRO_PORT: '3001' }
    : process.env,
})

let proxy
if (localProxy) {
  proxy = http.createServer((req, res) => {
    let hostname
    try { hostname = new URL(`http://${req.headers.host}`).hostname } catch {}
    if (!['localhost', '127.0.0.1', '[::1]'].includes(hostname) || !req.url?.startsWith('/')) {
      res.writeHead(403)
      res.end('Local development access only')
      return
    }
    const headers = { ...req.headers }
    for (const key of Object.keys(headers)) {
      if (key === 'forwarded' || key.startsWith('x-forwarded-')) delete headers[key]
    }
    const upstream = http.request({ host: '127.0.0.1', port: 3001, path: req.url, method: req.method, headers }, reply => {
      res.writeHead(reply.statusCode, reply.headers)
      reply.pipe(res)
    })
    upstream.on('error', () => {
      if (!res.headersSent) res.writeHead(503)
      res.end('Web backend unavailable')
    })
    res.on('close', () => upstream.destroy())
    req.pipe(upstream)
  })
  proxy.on('error', error => { console.error(error); child.kill('SIGTERM') })
  proxy.listen(Number(process.env.PORT || 3000), '0.0.0.0')
}

for (const signal of ['SIGTERM', 'SIGINT']) {
  process.on(signal, () => { proxy?.close(); child.kill(signal) })
}
child.on('error', error => { console.error(error); proxy?.close(); process.exit(1) })
child.on('exit', code => { proxy?.close(); process.exit(code ?? 1) })
