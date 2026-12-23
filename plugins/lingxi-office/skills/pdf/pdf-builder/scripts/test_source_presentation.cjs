// Execute the real collector with a deterministic DOM facade. No rendering engine.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
const script = fs.readFileSync(path.join(__dirname,'qc_dom.js'),'utf8');
const base = {display:'block',visibility:'visible',opacity:'1',backgroundImage:'none',transform:'none',
  position:'static',writingMode:'horizontal-tb',clipPath:'none',filter:'none',mixBlendMode:'normal',
  maskImage:'none',textShadow:'none',boxShadow:'none',clip:'auto',fontFamily:'sans-serif',fontWeight:'400',
  fontSize:'16px',lineHeight:'24px',paddingLeft:'20',paddingTop:'20',paddingRight:'20',paddingBottom:'20',
  overflowX:'visible',overflowY:'visible',color:'rgb(0,0,0)',backgroundColor:'rgba(0, 0, 0, 0)',
  textTransform:'none',listStyleType:'none',listStyleImage:'none'};
async function capture(text, style={}, marker='normal', pseudo='none') {
  let page, leaf;
  const body={closest:()=>null};
  function element(isPage) {
    return {dataset:{},tagName:isPage?'SECTION':'LI',
      parentElement:isPage?body:null, scrollWidth:isPage?210*96/25.4:400,
      clientWidth:isPage?210*96/25.4:400,scrollHeight:isPage?297*96/25.4:40,
      clientHeight:isPage?297*96/25.4:40,
      closest(sel){return sel==='.page'?page:null},
      querySelectorAll(sel){return isPage && (sel==='*' || sel==='[data-pdf-qc-id]')?[leaf]:[]},
      getBoundingClientRect(){return isPage?{left:0,top:0,right:210*96/25.4,bottom:297*96/25.4,width:210*96/25.4,height:297*96/25.4}:
        {left:40,top:40,right:440,bottom:80,width:400,height:40}},
      contains(other){return this===other || isPage},removeAttribute(){}};
  }
  page=element(true);leaf=element(false);leaf.parentElement=page;
  const node={textContent:text,parentElement:leaf};
  const document={body,
    querySelectorAll(sel){return sel==='.page'?[page]:[]},
    createTreeWalker(root){let used=false;return {currentNode:null,nextNode(){
      if(root===page&&!used){used=true;this.currentNode=node;return true}return false}}},
    createRange(){let start=0;return {setStart(n,i){start=i},setEnd(){},getBoundingClientRect(){
      return {left:40+start*10,top:40,right:49+start*10,bottom:58}}}}};
  const collect=vm.runInNewContext('('+script+')',{document,scrollX:0,scrollY:0,
    NodeFilter:{SHOW_TEXT:4},Node:{DOCUMENT_POSITION_FOLLOWING:4},
    getComputedStyle(e,p){return p?{content:p==='::marker'?marker:pseudo}:{...base,...(e===leaf?style:{})}}});
  return collect({selector:'.page',prepare:false});
}
(async()=>{
  const tests=[
    ['case change','Focus Notes',{textTransform:'uppercase'},'normal','source.text_transform'],
    ['already uppercase','FOCUS NOTES',{textTransform:'uppercase'},'normal',null],
    ['literal intended text','FOCUS NOTES',{},'normal',null],
    ['unicode transform','中文 Notes',{textTransform:'capitalize'},'normal','source.text_transform'],
    ['default numbers','Item',{display:'list-item',listStyleType:'decimal'},'normal','source.list_marker'],
    ['default bullets','Item',{display:'list-item',listStyleType:'disc'},'normal','source.list_marker'],
    ['literal numbering','1. Item',{display:'list-item',listStyleType:'none'},'normal',null],
    ['custom marker','Item',{display:'list-item',listStyleType:'none'},'"X"','source.list_marker'],
    ['non-list inherited style','Item',{display:'block',listStyleType:'decimal'},'normal',null],
    ['explicitly suppressed marker','Item',{display:'list-item',listStyleType:'decimal'},'none',null],
  ];
  for(const [name,text,style,marker,rule] of tests){
    const report=await capture(text,style,marker);
    const findings=report.findings.filter(f=>['source.text_transform','source.list_marker'].includes(f.rule));
    if(rule) assert.ok(findings.some(f=>f.rule===rule && f.status==='fail'),name);
    else assert.equal(findings.length,0,name);
  }
  assert.ok((await capture('Text',{},'normal','"generated"')).findings.some(f=>f.rule==='source.generated_text'));
  assert.ok(!(await capture('Text',{},'normal','""')).findings.some(f=>f.rule==='source.generated_text'));
  console.log('PASS: 12 source-presentation DOM-facade cases (not real browser rendering)');
})().catch(e=>{console.error(e);process.exitCode=1});
