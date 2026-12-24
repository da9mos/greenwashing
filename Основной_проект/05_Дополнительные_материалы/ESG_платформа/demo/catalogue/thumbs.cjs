// Regenerate after covers.py. Ship the output so ordinary builds need no image tools.
const fs=require('node:fs')
const path=require('node:path')
const {execFileSync}=require('node:child_process')
const {createHash}=require('node:crypto')
const assert=require('node:assert/strict')
const library=require('./library.json')
const dest=path.join(__dirname,'thumbs')
fs.mkdirSync(dest,{recursive:true})
let total=0,small=0
for(const [stem,d] of Object.entries(library)){
 const source=path.join(__dirname,'covers',stem+'.webp')
 const original=fs.readFileSync(source)
 assert(createHash('sha256').update(original).digest('hex').startsWith(d.cover),stem)
 const size=d.w>d.h?['348','0']:['0','224']
 const webp=execFileSync('cwebp',['-quiet','-resize',...size,'-q','73','-m','5',source,'-o','-'])
 assert.equal(webp.toString('ascii',8,12),'WEBP')
 assert(webp.length<original.length,stem)
 fs.writeFileSync(path.join(dest,stem+'-'+d.cover+'.webp'),webp)
 total+=original.length;small+=webp.length
}
console.log(Object.keys(library).length,'covers:',total,'bytes ->',small,'bytes')
