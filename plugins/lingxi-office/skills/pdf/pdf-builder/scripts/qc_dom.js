/* Fixed-A4 source contract. No browser launch, screenshots, or external calls. */
async ({selector, prepare = false}) => {
  const pages = Array.from(document.querySelectorAll(selector));
  const findings = [];
  const note = (rule, status, page, element, expected, actual, severity = 'error') =>
    findings.push({rule, status, page, element, expected, actual, severity});
  const rect = r => [r.left + scrollX, r.top + scrollY, r.right + scrollX, r.bottom + scrollY];
  const local = (r, p) => [r[0]-p[0], r[1]-p[1], r[2]-p[0], r[3]-p[1]];
  const inside = (r, b, tolerance = 1.5) => r[0] >= b[0]-tolerance && r[1] >= b[1]-tolerance &&
    r[2] <= b[2]+tolerance && r[3] <= b[3]+tolerance;
  const visible = e => {
    const s = getComputedStyle(e), r = e.getBoundingClientRect();
    return s.display !== 'none' && s.visibility === 'visible' && Number(s.opacity) > 0 && r.width > 0 && r.height > 0;
  };
  const nontext = e => !!e.closest('script,style,template,noscript') || (!!e.closest('svg') && !e.closest('text,tspan'));
  const roman = value => {
    let result = '';
    for (const [n, s] of [[1000,'M'],[900,'CM'],[500,'D'],[400,'CD'],[100,'C'],[90,'XC'],[50,'L'],[40,'XL'],[10,'X'],[9,'IX'],[5,'V'],[4,'IV'],[1,'I']])
      while (value >= n) { result += s; value -= n; }
    return result;
  };
  let front = 0, body = 0;
  const labels = pages.map(p => p.dataset.section === 'cover' ? '' :
    p.dataset.section === 'front' ? roman(++front) : String(++body));
  const ids = new Set();
  for (const e of document.querySelectorAll('[id]')) {
    if (ids.has(e.id)) note('source.ids', 'fail', null, e.id, 'unique HTML id', 'duplicate');
    ids.add(e.id);
  }
  if (prepare) {
    for (const [index, page] of pages.entries()) {
      page.querySelectorAll('[data-page-number]').forEach(e => {e.textContent = labels[index];});
    }
    for (const link of document.querySelectorAll('[data-qc="toc"] a[href^="#"]')) {
      const id = decodeURIComponent(link.getAttribute('href').slice(1));
      const target = document.getElementById(id), slot = link.querySelector('[data-toc-page]');
      const targetPage = target && pages.indexOf(target.closest(selector));
      if (!slot || targetPage == null || targetPage < 0) {
        note('toc.target', 'fail', null, id, 'existing target and [data-toc-page]', 'missing');
      } else slot.textContent = labels[targetPage];
    }
    await document.fonts.ready;
    await Promise.all(Array.from(document.images).map(i => i.decode().catch(() => null)));
    await new Promise(resolve => setTimeout(resolve, 32));
    document.body.getBoundingClientRect(); // Flush layout even for a background IAB Guest.
  }
  const output = [];
  let elementCounter = 0;
  const idFor = e => {
    if (!e.dataset.pdfQcId) e.dataset.pdfQcId = `qc-${++elementCounter}`;
    return e.dataset.pdfQcId;
  };
  // Deterministic IDs are recreated for each capture; never change source files.
  document.querySelectorAll('[data-pdf-qc-id]').forEach(e => e.removeAttribute('data-pdf-qc-id'));
  const tableGroups = new Map();
  for (const [index, page] of pages.entries()) {
    const number = index + 1, pr = rect(page.getBoundingClientRect()), ps = getComputedStyle(page);
    const width = pr[2]-pr[0], height = pr[3]-pr[1];
    const bounds = [0, 0, width, height];
    const bodyBounds = [parseFloat(ps.paddingLeft), parseFloat(ps.paddingTop),
      width-parseFloat(ps.paddingRight), height-parseFloat(ps.paddingBottom)];
    const pg = {number, label: labels[index], role: page.dataset.section || 'body',
      width, height, bodyBounds, chars: [], codes: [], tables: [], toc: [], images: [], fonts: []};
    const pageID = idFor(page);
    if (Math.abs(width-210*96/25.4) > 2 || Math.abs(height-297*96/25.4) > 2)
      note('source.a4', 'fail', number, pageID, 'fixed 210mm x 297mm .page', {width,height});
    if (page.parentElement.closest(selector)) note('source.pages', 'fail', number, pageID, 'non-nested pages', 'nested');
    if (!['cover','front','body'].includes(pg.role)) note('source.section', 'unknown', number, pageID, 'cover/front/body', pg.role);
    if (page.scrollWidth > page.clientWidth+1 || page.scrollHeight > page.clientHeight+1)
      note('source.overflow', 'fail', number, pageID, 'content within page', [page.scrollWidth,page.scrollHeight]);
    for (const e of [page, ...page.querySelectorAll('*')]) {
      if (nontext(e) || !visible(e)) continue;
      const s = getComputedStyle(e), eid = idFor(e);
      const before = getComputedStyle(e, '::before').content, after = getComputedStyle(e, '::after').content;
      if ([before,after].some(v => v && !['none','normal','""',"''"].includes(v)))
        note('source.generated_text', 'fail', number, eid, 'real DOM text; move generated content into text nodes', [before,after]);
      if (s.display === 'list-item') {
        const marker = getComputedStyle(e, '::marker');
        const custom = marker.content && !['none','normal','""',"''"].includes(marker.content);
        const suppressed = ['none','""',"''"].includes(marker.content);
        if (!suppressed && (custom || s.listStyleType !== 'none' || s.listStyleImage !== 'none'))
          note('source.list_marker', 'fail', number, eid,
            'write numbering/bullets as real DOM text and disable generated markers',
            {type:s.listStyleType,image:s.listStyleImage,content:marker.content});
      }
      if (s.backgroundImage !== 'none') note('source.background_image','unknown',number,eid,'explicit img or svg for resource checks',s.backgroundImage);
      if (s.transform !== 'none' || ['fixed','sticky'].includes(s.position) || s.writingMode !== 'horizontal-tb' ||
          s.clipPath !== 'none' || s.filter !== 'none' || s.mixBlendMode !== 'normal' || Number(s.opacity) !== 1 ||
          (s.maskImage && s.maskImage !== 'none') || s.textShadow !== 'none' || s.boxShadow !== 'none' || s.clip !== 'auto')
        note('source.layout', 'unknown', number, eid, 'untransformed opaque horizontal layout',
          {transform:s.transform,position:s.position,opacity:s.opacity,clip:s.clipPath,filter:s.filter,shadow:s.textShadow});
    }
    const walker = document.createTreeWalker(page, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode, owner = node.parentElement;
      if (nontext(owner) || !node.textContent.trim()) continue;
      const eid = idFor(owner), style = getComputedStyle(owner);
      if (!visible(owner)) {
        note('source.hidden_text', 'unknown', number, eid, 'visible authored text', node.textContent.slice(0,80));
        continue;
      }
      if (style.textTransform && style.textTransform !== 'none' && /\p{L}/u.test(node.textContent)) {
        // Do not approximate locale-sensitive casing or silently change authored text.
        const ascii = /^[\x00-\x7f]*$/.test(node.textContent);
        const transform = style.textTransform;
        const unchanged = ascii && ((transform === 'uppercase' && node.textContent === node.textContent.toUpperCase()) ||
          (transform === 'lowercase' && node.textContent === node.textContent.toLowerCase()));
        if (!unchanged)
          note('source.text_transform', 'fail', number, eid,
            'write intended displayed text directly and use text-transform:none',
            {transform,text:node.textContent.slice(0,120)});
      }
      const region = owner.closest('[data-region]')?.dataset.region || 'body';
      if (/[\u3400-\u9fff]/u.test(node.textContent)) {
        const spec={family:style.fontFamily.split(',')[0].trim().replace(/^['"]|['"]$/g,''),weight:style.fontWeight};
        if(!pg.fonts.some(f=>f.family===spec.family&&f.weight===spec.weight))pg.fonts.push(spec);
      }
      if (parseFloat(style.lineHeight)/parseFloat(style.fontSize)<1.1)
        note('layout.line_spacing','pass',number,eid,'review compact line spacing',style.lineHeight,'warning');
      if (!['body','header','footer'].includes(region)) note('source.region','unknown',number,eid,'body/header/footer',region);
      const code = owner.closest('pre'), role = code ? 'code' : region;
      let offset = 0;
      for (const char of node.textContent) {
        const range = document.createRange(); range.setStart(node, offset); offset += char.length; range.setEnd(node, offset);
        if (/\s/u.test(char)) continue;
        const r = local(rect(range.getBoundingClientRect()), pr);
        if (r[2] <= r[0] || r[3] <= r[1]) {
          note('source.text_geometry', 'unknown', number, eid, 'measurable glyph', char); continue;
        }
        if (!inside(r, region === 'body' ? bodyBounds : bounds))
          note('source.text_bounds', 'fail', number, eid, region === 'body' ? bodyBounds : bounds, {text:char,rect:r});
        if (parseFloat(style.fontSize) < 8*96/72-.01)
          note('source.font_size','fail',number,eid,'font >= 8pt',parseFloat(style.fontSize)*72/96);
        for (let ancestor = owner; ancestor && ancestor !== page; ancestor = ancestor.parentElement) {
          const a = getComputedStyle(ancestor);
          if (['hidden','clip','auto','scroll'].includes(a.overflowX) || ['hidden','clip','auto','scroll'].includes(a.overflowY)) {
            const ar = local(rect(ancestor.getBoundingClientRect()), pr);
            if (!inside(r, ar)) { note('source.clipping','fail',number,eid,ar,{text:char,rect:r}); break; }
          }
        }
        const cell = owner.closest('th,td');
        pg.chars.push({text:char,rect:r,element:eid,role,code:code ? idFor(code) : null,
          cell:cell ? idFor(cell) : null,
          color:style.color,size:parseFloat(style.fontSize)*72/96});
      }
    }
    for (const pre of page.querySelectorAll('pre')) {
      const s = getComputedStyle(pre), eid = idFor(pre);
      const children = pre.querySelectorAll('*');
      if (!pre.querySelector('code') || !['pre','pre-wrap','break-spaces'].includes(s.whiteSpace) ||
          Array.from(children).some(c => !['pre','pre-wrap','break-spaces'].includes(getComputedStyle(c).whiteSpace)))
        note('code.whitespace','fail',number,eid,'<pre><code> preserving whitespace',s.whiteSpace);
      pg.codes.push({element:eid,raw:pre.textContent,whiteSpace:s.whiteSpace,tabSize:s.tabSize,
        rect:local(rect(pre.getBoundingClientRect()),pr)});
      if (pre.scrollWidth > pre.clientWidth+1 || pre.scrollHeight > pre.clientHeight+1)
        note('code.clipping','fail',number,eid,'code fits its container',{width:pre.scrollWidth,clientWidth:pre.clientWidth});
    }
    for (const table of page.querySelectorAll('table')) {
      const eid = idFor(table), rows = []; let carry = [], expectedCols = 0;
      if (!table.tHead) note('table.header','fail',number,eid,'explicit thead','missing');
      for (const row of table.rows) {
        const occupied = carry.map(v => v > 0), next = carry.map(v => Math.max(0,v-1)); let col = 0;
        for (const cell of row.cells) {
          while (occupied[col]) col++;
          const span = cell.colSpan, down = cell.rowSpan;
          if (down < 1) note('table.rowspan','unknown',number,eid,'finite rowSpan >= 1',down);
          for (let c=col;c<col+span;c++) {if(occupied[c]) note('table.grid','fail',number,eid,'non-overlapping cells',c); occupied[c]=true; next[c]=Math.max(next[c]||0,down-1);}
          col += span;
        }
        const cols = occupied.length;
        if (!expectedCols) expectedCols=cols;
        if (cols !== expectedCols || Array.from({length:expectedCols},(_,i)=>occupied[i]).some(v=>!v))
          note('table.columns','fail',number,idFor(row),expectedCols,cols);
        carry = next;
        const rr = local(rect(row.getBoundingClientRect()),pr);
        if (!inside(rr,bodyBounds)) note('table.row_bounds','fail',number,idFor(row),bodyBounds,rr);
        rows.push({element:idFor(row),rect:rr,cells:Array.from(row.cells).map(c=>({element:idFor(c),text:c.textContent,
          rect:local(rect(c.getBoundingClientRect()),pr),colSpan:c.colSpan,rowSpan:c.rowSpan}))});
      }
      if (carry.some(v=>v>0)) note('table.rowspan','fail',number,eid,'row spans stay inside fragment',carry);
      const header = table.tHead?.textContent.replace(/\s+/g,' ').trim() || '';
      const group = table.dataset.tableGroup;
      if (group && tableGroups.has(group) && tableGroups.get(group) !== header)
        note('table.repeated_header','fail',number,eid,tableGroups.get(group),header);
      if (group) tableGroups.set(group,header);
      const normalFlow=e=>{const s=getComputedStyle(e);return s.position==='static'&&s.cssFloat==='none'&&
        !['flex','inline-flex','grid','inline-grid'].includes(s.display);};
      const followers=[]; let supported=table.parentElement===page && ps.display==='block' && normalFlow(table) &&
        Array.from(table.querySelectorAll('*')).every(normalFlow);
      for(let sibling=table.nextElementSibling;sibling;sibling=sibling.nextElementSibling){
        if(['header','footer'].includes(sibling.dataset.region))continue;
        if(!visible(sibling))continue;
        if(!normalFlow(sibling) || getComputedStyle(sibling).display!=='block' || sibling.matches('table,pre,img,svg,canvas,[data-qc="toc"]') ||
           sibling.querySelector('table,pre,img,svg,canvas,[data-qc="toc"]')) supported=false;
        for(const e of [sibling,...sibling.querySelectorAll('*')]){
          if(!normalFlow(e))supported=false;
          followers.push(idFor(e));
        }
      }
      pg.tables.push({element:eid,rect:local(rect(table.getBoundingClientRect()),pr),columns:expectedCols,rows,group:group||null,header,
        reflow:{schemaVersion:1,supported,followers}});
    }
    for (const link of page.querySelectorAll('[data-qc="toc"] a[href^="#"]')) {
      const targetID = decodeURIComponent(link.getAttribute('href').slice(1)), target = document.getElementById(targetID);
      const targetPage = target && pages.indexOf(target.closest(selector)), slot = link.querySelector('[data-toc-page]');
      if (!target || targetPage < 0 || !slot) note('toc.target','fail',number,idFor(link),'heading and page slot',targetID);
      else {
        if (!/^H[1-6]$/.test(target.tagName)) note('toc.target','fail',number,idFor(link),'heading target',target.tagName);
        const titleCopy=link.cloneNode(true);titleCopy.querySelectorAll('[data-toc-page]').forEach(e=>e.remove());
        if(titleCopy.textContent.replace(/\s+/g,'')!==target.textContent.replace(/\s+/g,''))
          note('toc.title','fail',number,idFor(link),target.textContent,titleCopy.textContent);
        if (slot.textContent !== labels[targetPage]) note('toc.page','fail',number,idFor(slot),labels[targetPage],slot.textContent);
        pg.toc.push({element:idFor(link),target:targetID,page:targetPage+1,label:labels[targetPage]});
      }
    }
    for (const image of page.querySelectorAll('img,svg,canvas')) {
      if (!visible(image)) continue;
      const ir = local(rect(image.getBoundingClientRect()),pr);
      if (!inside(ir,bodyBounds)) note('image.bounds','fail',number,idFor(image),bodyBounds,ir);
      if (image.tagName === 'CANVAS') note('image.canvas','unknown',number,idFor(image),'static image or SVG','canvas');
      if (image.tagName === 'IMG' && (!image.complete || !image.naturalWidth)) note('image.loaded','fail',number,idFor(image),'loaded image','missing');
      pg.images.push({element:idFor(image),rect:ir,kind:image.tagName});
    }
    // Paint-order evidence for text occlusion. Normal ancestor backgrounds are legal.
    const owners = new Map([page,...page.querySelectorAll('[data-pdf-qc-id]')].map(e=>[e.dataset.pdfQcId,e]));
    const paint = Array.from(page.querySelectorAll('*')).filter(visible).filter(e=> {
      const s = getComputedStyle(e); return /rgba?\(/.test(s.backgroundColor) && s.backgroundColor !== 'rgba(0, 0, 0, 0)' || ['IMG','SVG','CANVAS'].includes(e.tagName);
    });
    for (const cover of paint) {
      const cr=local(rect(cover.getBoundingClientRect()),pr), cs=getComputedStyle(cover);
      for (const ch of pg.chars) {
        const owner=owners.get(ch.element); if (!owner || cover.contains(owner)) continue;
        const cx=(ch.rect[0]+ch.rect[2])/2, cy=(ch.rect[1]+ch.rect[3])/2;
        if(cx<cr[0]||cx>cr[2]||cy<cr[1]||cy>cr[3]) continue;
        const os=getComputedStyle(owner), cz=parseInt(cs.zIndex)||0, oz=parseInt(os.zIndex)||0;
        const follows=!!(owner.compareDocumentPosition(cover)&Node.DOCUMENT_POSITION_FOLLOWING);
        if(cz<oz || (cz===oz && !follows)) continue;
        const alpha=cs.backgroundColor.match(/rgba\([^,]+,[^,]+,[^,]+,\s*([\d.]+)\)/);
        if (!alpha || Number(alpha[1])===1 || ['IMG','SVG','CANVAS'].includes(cover.tagName))
          note('source.occlusion','fail',number,ch.element,'uncovered text',{cover:idFor(cover),text:ch.text});
        else note('source.occlusion','unknown',number,ch.element,'no ambiguous translucent overlay',idFor(cover));
        break;
      }
    }
    // Text/text collisions use glyph rectangles rather than parent element boxes.
    const bins=new Map();
    for(const ch of pg.chars){
      const cx=(ch.rect[0]+ch.rect[2])/2, cy=(ch.rect[1]+ch.rect[3])/2;
      const bx=Math.floor(cx/32),by=Math.floor(cy/32);
      for(let x=bx-1;x<=bx+1;x++) for(let y=by-1;y<=by+1;y++) for(const prev of bins.get(`${x}:${y}`)||[]){
        if(ch.element===prev.element) continue;
        const a=owners.get(ch.element),b=owners.get(prev.element); if(a?.contains(b)||b?.contains(a))continue;
        const iw=Math.min(ch.rect[2],prev.rect[2])-Math.max(ch.rect[0],prev.rect[0]);
        const ih=Math.min(ch.rect[3],prev.rect[3])-Math.max(ch.rect[1],prev.rect[1]);
        if(iw>1.5&&ih>2)note('source.text_overlap','fail',number,ch.element,'separate text runs',{other:prev.element,overlap:[iw,ih]});
      }
      const key=`${bx}:${by}`; if(!bins.has(key))bins.set(key,[]);bins.get(key).push(ch);
    }
    if (!pg.chars.length && !pg.images.length) note('source.empty_page','fail',number,pageID,'text or image content','empty');
    const textArea=pg.chars.filter(c=>c.role==='body').reduce((a,c)=>a+(c.rect[2]-c.rect[0])*(c.rect[3]-c.rect[1]),0);
    pg.density=textArea/Math.max(1,(bodyBounds[2]-bodyBounds[0])*(bodyBounds[3]-bodyBounds[1]));
    pg.metrics={glyphBoxCoverage:pg.density,padding:[ps.paddingTop,ps.paddingRight,ps.paddingBottom,ps.paddingLeft]};
    if(pg.density>.65)note('layout.density','pass',number,pageID,'review compact layout',pg.density,'warning');
    output.push(pg);
  }
  // Authored visible text outside .page would otherwise escape the manifest.
  const outside = document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
  while(outside.nextNode()){
    const n=outside.currentNode,e=n.parentElement;
    if(n.textContent.trim()&&!nontext(e)&&!e.closest(selector)&&visible(e))
      note('source.outside_page','fail',null,idFor(e),'all content in .page',n.textContent.slice(0,80));
  }
  return {schemaVersion:1,profile:'fixed-a4-v1',pages:output,findings,
    scope:'structure-and-layout; excludes factual, semantic and aesthetic correctness'};
}
