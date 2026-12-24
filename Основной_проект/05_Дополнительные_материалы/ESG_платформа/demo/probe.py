"""Optional second, external network probe. Run as an unprivileged account with Chrome and Playwright."""
import json
import os
import statistics
import tempfile
from playwright.sync_api import sync_playwright

URL = 'https://synapt.tech/esg/'
with tempfile.TemporaryDirectory() as home, sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path='/usr/bin/google-chrome', headless=True,
                                 chromium_sandbox=True, env={**os.environ, 'HOME': home})
    try:
        for kbps, delay in [(128,400),(400,400),(64,600)]:
            runs = []
            for _ in range(5):
                context = browser.new_context(viewport={'width':390,'height':844},
                                              device_scale_factor=2, is_mobile=True, has_touch=True)
                page = context.new_page()
                cdp = context.new_cdp_session(page)
                cdp.send('Network.enable')
                cdp.send('Network.setCacheDisabled', {'cacheDisabled': True})
                cdp.send('Network.emulateNetworkConditions', {
                    'offline': False, 'latency': delay, 'downloadThroughput':kbps*125,
                    'uploadThroughput':8000,'connectionType':'cellular3g'})
                page.add_init_script("""window.lcp = 0;
                 new PerformanceObserver(l=>{window.lcp=l.getEntries().at(-1).startTime})
                  .observe({type:'largest-contentful-paint',buffered:true});""")
                response = page.goto(URL, wait_until='load')
                assert response.status == 200
                page.wait_for_selector('#q')
                page.locator('#welcome').wait_for(state='hidden')
                page.wait_for_function("()=>performance.getEntriesByName('hero-images').length>0")
                page.wait_for_timeout(720)
                metrics = page.evaluate("""()=>{
                    const n=performance.getEntriesByType('navigation')[0]
                    return {images:performance.getEntriesByName('hero-images')[0].startTime,ttfb:n.responseStart,fcp:performance.getEntriesByName('first-contentful-paint')[0].startTime,
                      lcp:window.lcp,submit:performance.getEntriesByName('submit-ready')[0].startTime,
                      ready:performance.getEntriesByName('search-ready')[0].startTime,
                      welcome:performance.getEntriesByName('welcome-dismissed')[0].startTime,
                      load:n.loadEventEnd,html:n.encodedBodySize}
                }""")
                metrics={k: round(v) for k,v in metrics.items()}
                print(json.dumps(dict(kbps=kbps,latency=delay,**metrics)),flush=True)
                runs.append(metrics)
                context.close()
            print(json.dumps(dict(kbps=kbps,latency=delay,median={
                k:statistics.median(row[k] for row in runs) for k in runs[0]})),flush=True)
    finally:
        browser.close()
