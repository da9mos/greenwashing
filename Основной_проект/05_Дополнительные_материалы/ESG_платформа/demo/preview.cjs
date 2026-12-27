const http=require('node:http'),fs=require('node:fs'),path=require('node:path'),{gzipSync}=require('node:zlib')
const root=process.argv[2]||path.join(__dirname,'dist')
const list=require('./catalogue/library.json')
const originals=path.resolve(process.env.ESG_ORIGINALS||path.join(__dirname,'../originals'))
const ext={io:'ИО',our:'ОУР',go:'ГО',eo:'ЭО'}
http.createServer((req,res)=>{
 const pathname=new URL(req.url,'http://localhost').pathname
 const csv='Сводка_30_компаний.csv'
 const name=pathname==='/'?'index.html':pathname==='/'+encodeURIComponent(csv)?csv:pathname.slice(1)
 const reject=()=>res.writeHead(404).end()
 if(!['GET','HEAD'].includes(req.method))return reject()
 const page=name.match(/^pages\/([A-Z]{4}-20\d\d-(?:our|io|go|eo))\/\d{1,3}(?:-hd)?\.webp$/)
 if(page&&list[page[1]]){
   const r=http.request({hostname:'127.0.0.1',port:19879,path:'/esg/'+name,method:req.method},proxy=>{
     res.writeHead(proxy.statusCode,proxy.headers);proxy.pipe(res)
   })
   r.on('error',()=>res.writeHead(503).end());return r.end()
 }
 const pdf=name.match(/^reports\/([A-Z]{4}-20\d\d-(our|io|go|eo))\.pdf$/)
 if(pdf&&list[pdf[1]]){
   const file=path.join(originals,pdf[1].replace(/[^-]+$/,ext[pdf[2]])+'.pdf')
   const size=fs.statSync(file).size
   const range=/^bytes=(\d+)-(\d*)$/.exec(req.headers.range||'')
   const start=range?+range[1]:0,end=range?.[2]?Math.min(size-1,+range[2]):size-1
   if(start>end)return res.writeHead(416).end()
   if(range)res.setHeader('Content-Range',`bytes ${start}-${end}/${size}`)
   res.writeHead(range?206:200,{'Content-Type':'application/pdf','Content-Length':end-start+1,'Accept-Ranges':'bytes'})
   if(req.method==='HEAD')return res.end()
   return fs.createReadStream(file,{start,end}).pipe(res)
 }
 if(name!==csv&&!/^((?:journal-[A-Z]{4}|lines)-[a-f0-9]{12}\.json|sw\.js|(?:index|claims|chat)\.html|(?:report|marks|library|guide)-[a-f0-9]{12}\.js|(?:art|covers)\/[\w-]+\.webp)$/.test(name)||!fs.existsSync(path.join(root,name)))return reject()
 const bytes=fs.readFileSync(path.join(root,name))
 const gzip=!name.endsWith('.webp')&&/\bgzip\b/.test(req.headers['accept-encoding']||'')
 const data=gzip?gzipSync(bytes):bytes
 res.writeHead(200,{'Content-Type':({csv:'text/csv; charset=utf-8',json:'application/json; charset=utf-8',html:'text/html; charset=utf-8',js:'application/javascript; charset=utf-8',webp:'image/webp'}[name.split('.').pop()]),'Content-Encoding':gzip?'gzip':'identity','Content-Length':data.length,'Cache-Control':'no-cache','Vary':'Accept-Encoding'})
 res.end(data)
}).listen(Number(process.env.ESG_PREVIEW_PORT||19686),'127.0.0.1',()=>console.log('Preview on 127.0.0.1'))
