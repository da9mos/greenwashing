/* Each sample uses an empty cache and a separate browser context. */
const {chromium} = require('playwright')
const [url, count = '3', mode = 'current'] = process.argv.slice(2)
const cases = process.argv[5] === 'baseline' ? [[128,400]] : [[128,400],[400,400],[64,600],[0,0]]
;(async () => {
  const browser = await chromium.launch()
  try {
    for (const [kbps, latency] of cases) {
      const results = []
      for (let i = 0; i < Number(count); i++) {
        const context = await browser.newContext({ viewport:{width:390,height:844},isMobile:true,hasTouch:true, deviceScaleFactor:2 })
        const page = await context.newPage()
        const cdp = await context.newCDPSession(page)
        await cdp.send('Network.enable')
        await cdp.send('Network.setCacheDisabled',{cacheDisabled:true})
        if(kbps) await cdp.send('Network.emulateNetworkConditions',{offline:false,latency,downloadThroughput:kbps*125,uploadThroughput:64000/8,connectionType:'cellular3g'})
        await page.addInitScript(()=>{
          window.lcp = 0
          window.cls = 0
          new PerformanceObserver(l=>{window.lcp=l.getEntries().at(-1).startTime}).observe({type:'largest-contentful-paint',buffered:true})
          new PerformanceObserver(l=>{for(const e of l.getEntries()) if(!e.hadRecentInput) window.cls+=e.value}).observe({type:'layout-shift',buffered:true})
        })
        const response = await page.goto(url,{waitUntil:'load',timeout:60000})
        if(!response.ok()) throw Error('HTTP '+response.status())
        if(mode==='old') await page.waitForSelector('#company option',{state:'attached',timeout:60000})
        else await page.waitForSelector('#q')
        if(mode!=='old')await page.locator('#welcome').waitFor({state:'hidden'})
        await page.waitForFunction(()=>performance.getEntriesByName('hero-images').length>0,null,{timeout:40000})
        await page.waitForTimeout(720)
        const metrics = await page.evaluate(()=>{
          const n=performance.getEntriesByType('navigation')[0], r=performance.getEntriesByType('resource')
          return {images:performance.getEntriesByName('hero-images')[0]?.startTime,ttfb:n.responseStart, fcp:performance.getEntriesByName('first-contentful-paint')[0]?.startTime,lcp:window.lcp,submit:performance.getEntriesByName('submit-ready')[0]?.startTime, ready:performance.getEntriesByName('search-ready')[0]?.startTime ?? r.at(-1)?.responseEnd,welcome:performance.getEntriesByName('welcome-dismissed')[0]?.startTime ?? 0,load:n.loadEventEnd,cls:window.cls, requests:1+r.length,html:n.encodedBodySize,total:n.transferSize+r.reduce((acc,t)=>acc+t.transferSize,0)}
        })
        const clean=Object.fromEntries(Object.entries(metrics).map(([k,v])=>[k,k==='cls'?v:Math.round(v)]))
        results.push(clean)
        console.log(JSON.stringify({mode,kbps,latency,run:i+1,...clean}))
        await context.close()
      }
      const median = Object.fromEntries(Object.keys(results[0]).map(k=>[k,results.map(r=>r[k]).sort((a,b)=>a-b)[Math.floor(results.length/2)]]))
      console.log(JSON.stringify({mode,kbps,latency,median}))
    }
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
