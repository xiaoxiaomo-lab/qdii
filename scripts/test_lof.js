const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync(__dirname+'/../index.html','utf8');
const js=html.match(/<script>([\s\S]*?)<\/script>/)[1];
new vm.Script(js);
const bars={},futures={},quotes={},info={};
const api=vm.runInNewContext(js.slice(js.indexOf('const number ='),js.indexOf('const today ='))+
  js.slice(js.indexOf('function fut(cat)'),js.indexOf('function quotaRow('))+
  ';({parityRows,lofCorrection,marketRow})',{bars,futures,quotes,info,days:86400000,returns:{},fees:{},trading:()=>true,errorQuote:false,today:()=>'2026-12-21'});
bars.parity=api.parityRows({data:{searchlist:['USD/CNY']},records:[
  {date:'2026-12-21',values:['6.7083']},{date:'2026-12-18',values:['6.7060']},{date:'2026-12-17',values:['6.7087']}]});
for(const [code,cat,ix,key,price,nav,start,end,ref,current] of [
 ['161125','sp','usINX','ES',3.119,2.9369,7196.6,7301.33,7372,7378.515],
 ['161130','ndx','usNDX','NQ',4.495,4.1217,27406.29,27826.76,28118.25,28171.148]]){
  quotes[code]={price};info[code]={nav,date:'2026-12-17'};
  bars[ix]=[['2026-12-17',start],['2026-12-18',end]];
  futures[key]={date:'2026-12-21',value:(current/ref-1)*100,lines:[
    ['2026-12-21',ref,'2026-12-21 07:00:00'],['10:41',current,'2026-12-21 10:41:00']]};
  const r=api.marketRow({cat,code});
  assert(Math.abs(r.est-nav*end/start*6.7083/6.7087*current/ref)<1e-10);
  console.log(code,r.est.toFixed(5),r.live.toFixed(3)+'%');
  info[code].date='2026-12-16';
  assert.equal(api.marketRow({cat,code}).live,null);
  quotes[code].iopv=nav;
  assert.equal(api.marketRow({cat,code}).est,nav*(1+futures[key].value/100));
}
for(const [day,next,h] of [['2026-12-17','2026-12-18','05'],['2026-06-17','2026-06-18','04']]){
  const lines=[[day,90,day+' 07:00:00'],['x',100,next+' '+h+':00:00']];
  assert.equal(api.lofCorrection({lines},day).value,0);
  lines.push(['x',101,next+' '+h+':01:00']);
  assert(Math.abs(api.lofCorrection({lines},day).value-1)<1e-10);
}
