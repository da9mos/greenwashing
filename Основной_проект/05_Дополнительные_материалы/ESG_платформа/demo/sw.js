// Only the public entry page and its four versioned scripts are cacheable. Never intercept a registry POST or external source.
const base=self.registration.scope
const urls=[base,...Object.values(files).map(f=>new URL(f,base).href)]
const key='sber-esg-assets-'+release
self.addEventListener('install',e=>e.waitUntil((async()=>{
 if(new URL(base).pathname!='/esg/')throw Error('Unexpected scope')
 const cache=await caches.open(key)
 await cache.addAll(urls.map(url=>new Request(url,{credentials:'omit',cache:url===base?'no-cache':'force-cache'})))
 await self.skipWaiting()
})()))
self.addEventListener('activate',e=>e.waitUntil((async()=>{
 for(const k of await caches.keys())if(k!==key&&/^sber-esg-assets-[a-f0-9]{12}$/.test(k))await caches.delete(k)
 await self.clients.claim()
})()))
self.addEventListener('fetch',e=>{
 const r=e.request
 const url=r.url.startsWith(base)&&/^\?v=\d+(?:\.\d+)?$/.test(r.url.slice(base.length))?base:r.url
 if(r.method!=='GET'||!urls.includes(url))return
 e.respondWith((async()=>{
   // The unversioned page selects the release. Only use its saved copy offline.
   if(url===base){
     try{
       const fresh=await fetch(r,{cache:'no-cache'})
       if(fresh.ok||fresh.status<500)return fresh
       return await caches.match(base,{cacheName:key,ignoreVary:true})||fresh
     }catch(err){
       const saved=await caches.match(base,{cacheName:key,ignoreVary:true})
       if(saved)return saved
       throw err
     }
   }
   const hit=await caches.match(url,{cacheName:key,ignoreVary:true})
   if(!hit)return fetch(r)
   return hit
 })())
})
