// Read the scorecard's own Variant E weights. Never replace a missing component by zero.
const {execFileSync}=require('node:child_process')
const {join}=require('node:path')
const assert=require('node:assert/strict')
const src='Сводка_30_компаний.csv'
const fields=['C1','C2','C3','C4_observed','C5']
const names=['Противоречия','Декларации','Невыполненные цели','Внешние события','Заверение отчётов']
const keys=['contradiction_rate','declaration_rate','missed_goals_rate','external_facts_pressure','disclosure_and_assurance_flag']
const fmt=n=>n.toFixed(3).replace('.',',')
const number=s=>{
 if(s==='')return null
 assert(typeof s==='string'&&s.trim()&&Number.isFinite(+s),'Invalid score field')
 return Number(s)
}
function decode(r,weights){
 const code=r.company_id
 const [total,confirmed,conflicts,declarations,verified]=['total_claims','supported','contradicted','declarative','verified_claims'].map(k=>number(r[k]))
 assert([total,confirmed,conflicts,declarations,verified].every(n=>Number.isInteger(n)&&n>=0))
 const missed=number(r.missed_goals),facts=number(r.fact_conflicts)
 assert(Number.isInteger(missed)&&Number.isInteger(facts)&&missed>=0&&facts>=0&&missed+facts===conflicts,code)
 const open=total-verified-declarations
 assert(verified===confirmed+conflicts && total>0 && open===0,code)
 const values=fields.map(k=>number(r[k]))
 const sum=values.reduce((n,v,i)=>v===null?n:n+weights[i],0)
 const count=values.filter(v=>v!==null).length
 const index=number(r.index_e_observed)
 assert.equal(count,+r.component_count,code)
 assert.equal(index!==null,r.status==='ok',code)
 assert.equal(index!==null,verified>=3&&count>=3,code)
 if(verified)assert(Math.abs(values[0]-conflicts/verified)<1e-7,code)
 assert(Math.abs(values[1]-declarations/total)<1e-7,code)
 const descriptions=[
   `Пропущенные цели — ${missed}, опровергнутые результаты — ${facts}. В знаменателе только однозначные решения.`,
   'Класс D включает заявления без достаточных доказательств. Он не означает, что заявление ложно.',
   'Доля невыполненных целей среди целей с известным итогом.',
   'Число событий делим на пять, ограничивая результат единицей. Поправка учитывает размер компании.',
   'Изменение заверения отчётности по годам. Заключение по отчёту само по себе не подтверждает отдельную цифру.'
 ]
 const formulas=[conflicts+'/'+verified,declarations+'/'+total,'Доля невыполненных целей',
   values[3]===null?'':fmt(number(r.C4_raw))+' × √('+fmt(number(r.h_med_observed))+' / '+fmt(number(r.h_avg))+'), максимум 1',
   'Шкала заверения']
 const factors=values.map((value,i)=>{
   const name=names[i]
   if(value===null)return {name,value,weight:0,contribution:0,formula:'Нет данных',src,explain:'Недостаточно данных. Показатель не вошёл в индекс.'}
   assert(value>=0&&value<=1&&sum>0,code)
   const weight=weights[i]/sum
   return {name,value,weight,contribution:weight*value,formula:formulas[i]+' ≈ '+fmt(value),src,explain:descriptions[i]}
 })
 if(index!==null)assert(Math.abs(factors.reduce((s,f)=>s+f.contribution,0)-index)<1e-7,'Variant E mismatch for '+code)
 const reason=index!==null?'':r.reason||('Однозначных выводов — '+verified+', показателей — '+count+'. Нужно хотя бы по три.')
 return {code,missed,facts,total,confirmed,conflicts,declarations,open,index,score:index===null?null:fmt(index),factors,reason}
}
function snapshot(){
 const {config,source,rows:raw,quality,decisions}=JSON.parse(execFileSync('python3',[join(__dirname,'claims_data.py'),'--scores'],{encoding:'utf8'}))
 assert.equal(config.variant,'E')
 assert.equal(config.scale_mode,'sqrt')
 const weights=keys.map(key=>config.weights[key])
 const groups=require('./catalogue/companies.json')
 const rows=raw.map(r=>decode(r,weights)).sort((a,b)=>(b.index??-1)-(a.index??-1)||a.code.localeCompare(b.code))
 const count=rows.filter(r=>r.score!==null).length
 const total=rows.reduce((n,r)=>n+r.total,0)
 assert.equal(rows.length,30)
 assert.equal(total,1281)
 assert.deepEqual(new Set(rows.map(r=>r.code)),new Set(groups.map(r=>r.code)))
 rows.forEach((r,i)=>Object.assign(r,{rank:r.score===null?null:i+1,ratedCount:count,name:groups.find(g=>g.code===r.code).name}))
 return {rows,source,src,count,total,weights,quality,decisions}
}
module.exports={snapshot,decode}
