/* Sparse, viewport-only rendering. Cell content is always inserted as text. */
(() => {
  'use strict';
  const data = JSON.parse(document.getElementById('excel-data').textContent);
  const panes = [document.getElementById('excel-old'), document.getElementById('excel-new')];
  const changes = data.changes, selected = new Set();
  const lookup = new Map();
  changes.forEach((r,i)=>{if(!lookup.has(r[2]))lookup.set(r[2],i);});
  const names = [...new Set([...data.after.sheets, ...data.before.sheets].map(s => s.name))];
  let name = names[0], cursor = -1, syncing = false, layouts = [];
  const letter = n => {let s=''; for (;n;n=Math.floor((n-1)/26)) s=String.fromCharCode(65+(n-1)%26)+s;return s;};
  const coord = s => {const m=/^([A-Z]+)([1-9][0-9]*)$/.exec(s);if(!m)return null;return [Number(m[2]), [...m[1]].reduce((n,c)=>n*26+c.charCodeAt(0)-64,0)];};
  const location = s => {const i=s.lastIndexOf('!');return i<0?[s,'']:[s.slice(0,i),s.slice(i+1)];};
  const sheet = (book,n) => book.sheets.find(s=>s.name===n)||{name:n,rows:30,columns:12,cells:{},heights:{},widths:{},merges:[]};
  const offsets = (n,dimensions,base,start) => {const a=[start];for(let i=1;i<=n;i++)a.push(a[i-1]+(dimensions[i]??base));return a;};
  const lower = (a,x) => {let l=0,r=a.length-1;while(l<r){const m=(l+r+1)>>1;if(a[m]<=x)l=m;else r=m-1;}return l;};
  function selection() {
    document.getElementById('excel-selection').textContent=`${selected.size} changes selected`;
    const input=document.getElementById('excel-selected');if(input)input.value=JSON.stringify([...selected]);
    panes.forEach((p,i)=>render(i));
  }
  function details(ref) {
    const a=sheet(data.before,name).cells[ref]||{}, b=sheet(data.after,name).cells[ref]||{};
    const types=changes.filter(r=>r[2]===name+'!'+ref).map(r=>r[0]+' '+r[1]).join(', ');
    document.getElementById('excel-detail').textContent=`${name}!${ref} — ${types}\nPrevious: ${a.value||''}  Formula: ${a.formula||''}\nCurrent: ${b.value||''}  Formula: ${b.formula||''}\nNumber format: ${b.format||a.format||'General'}`;
  }
  function choose(ref) {
    document.getElementById('excel-range').value=ref;
    details(ref);
    changes.forEach((r,i)=>{if(r[2]===name+'!'+ref)selected.has(i)?selected.delete(i):selected.add(i);});
    selection();
  }
  function element(canvas,text,x,y,w,h,klass) {
    const el=document.createElement('div');el.className='excel-cell '+(klass||'');el.textContent=text;
    Object.assign(el.style,{left:x+'px',top:y+'px',width:w+'px',height:h+'px'});canvas.appendChild(el);return el;
  }
  function render(side) {
    if(!layouts[side])return;
    const pane=panes[side],canvas=pane.firstElementChild,{s,x,y,merges}=layouts[side];
    canvas.replaceChildren();
    const c0=Math.max(0,lower(x,pane.scrollLeft)),r0=Math.max(0,lower(y,pane.scrollTop));
    const c1=Math.min(s.columns,lower(x,pane.scrollLeft+pane.clientWidth)+2),r1=Math.min(s.rows,lower(y,pane.scrollTop+pane.clientHeight)+2);
    const painted=new Set();
    for(let r=r0;r<r1;r++)for(let c=c0;c<c1;c++){
      let rr=r,cc=c,endR=r+1,endC=c+1;
      const merged=merges.find(m=>r>=m[0]&&r<m[2]&&c>=m[1]&&c<m[3]);
      if(merged)[rr,cc,endR,endC]=merged;
      const ref=letter(cc+1)+(rr+1);if(painted.has(ref))continue;painted.add(ref);
      const cell=s.cells[ref]||{};
      const ix=lookup.get(name+'!'+ref)??lookup.get(name+'!'+(rr+1))??lookup.get(name+'!'+letter(cc+1))??-1;
      const change=changes[ix];let cls=change?(change[1]==='Cell formatting'?'excel-format':'excel-'+change[0].toLowerCase()):'';
      if((data.conflicts||[]).includes(name+'!'+ref))cls='excel-conflict';
      if(selected.has(ix))cls+=' excel-selected';
      const el=element(canvas,cell.value||(change&&change[0]==='Deleted'&&change[1]==='Cell'?change[3]:''),x[cc],y[rr],x[endC]-x[cc],y[endR]-y[rr],cls);
      Object.assign(el.style,{fontFamily:cell.font||'Calibri',fontSize:(cell.size||11)+'pt',fontWeight:cell.bold?'bold':'normal',fontStyle:cell.italic?'italic':'normal',color:cell.color||'#24292f',textAlign:cell.align||'left',whiteSpace:cell.wrap?'pre-wrap':'pre'});
      if(!change)el.style.background=cell.background||'#fff';
      el.style.textDecoration=cell.underline?'underline':'';
      el.style.alignContent=cell.vertical==='center'?'center':cell.vertical==='top'?'start':'end';
      for(const [edge,border] of Object.entries(cell.borders||{}))el.style['border'+edge[0].toUpperCase()+edge.slice(1)]=(border.style==='double'?'3px double':border.style==='thick'?'3px solid':'1px solid')+' '+border.color;
      el.title=cell.formula||cell.raw||'';el.setAttribute('role','gridcell');el.onclick=()=>choose(ref);
      if(change&&change[1]==='Cell'&&change[0]==='Modified'&&!cell.formula){
        const old=change[3].split(/(\s+)/),now=change[4].split(/(\s+)/);let start=0,end=0;
        while(start<Math.min(old.length,now.length)&&old[start]===now[start])start++;
        while(end<Math.min(old.length,now.length)-start&&old[old.length-1-end]===now[now.length-1-end])end++;
        const words=side?now:old;el.replaceChildren(document.createTextNode(words.slice(0,start).join('')));
        const mark=document.createElement('span');mark.className='excel-word';mark.textContent=words.slice(start,words.length-end).join('');el.append(mark,document.createTextNode(end?words.slice(-end).join(''):''));
      }
    }
    for(let c=c0;c<c1;c++)element(canvas,letter(c+1),x[c],pane.scrollTop,x[c+1]-x[c],24,'excel-header');
    for(let r=r0;r<r1;r++)element(canvas,String(r+1),pane.scrollLeft,y[r],44,y[r+1]-y[r],'excel-header');
  }
  function show(n) {
    name=n;
    layouts=[data.before,data.after].map((book,i)=>{
      const s=sheet(book,name),x=offsets(s.columns,s.widths,96,44),y=offsets(s.rows,s.heights,20,24);
      Object.assign(panes[i].firstElementChild.style,{width:x[x.length-1]+'px',height:y[y.length-1]+'px'});
      const merges=s.merges.map(m=>m.split(':').map(coord)).filter(m=>m.every(Boolean)).map(([a,b])=>[a[0]-1,a[1]-1,b[0],b[1]]);
      return {s,x,y,merges};
    });
    const tabs=document.getElementById('excel-tabs');tabs.replaceChildren();
    names.forEach(n=>{const b=document.createElement('button');b.type='button';const count=changes.filter(r=>location(r[2])[0]===n).length;b.textContent=n+(count?` (${count})`:'');b.setAttribute('aria-selected',n===name);b.onclick=()=>show(n);tabs.appendChild(b);});
    panes.forEach((p,i)=>render(i));
  }
  panes.forEach((p,i)=>p.addEventListener('scroll',()=>{render(i);if(!syncing){syncing=true;panes[1-i].scrollTop=p.scrollTop;panes[1-i].scrollLeft=p.scrollLeft;syncing=false;}}));
  document.getElementById('excel-mode').onchange=e=>{panes[0].style.display=e.target.value==='split'?'block':'none';panes.forEach((p,i)=>render(i));};
  document.getElementById('excel-select').onclick=()=>{
    const scope=document.getElementById('excel-scope').value,range=document.getElementById('excel-range').value.toUpperCase().trim().split(':').map(coord);
    if(!['Worksheet','Workbook'].includes(scope)&&(!range[0]||range.some(r=>!r))){document.getElementById('excel-detail').textContent='Enter a cell or range such as B5:D10.';return;}
    const [a,b=a]=range;
    changes.forEach((v,i)=>{const [n,ref]=location(v[2]),p=coord(ref);if(scope==='Workbook'||n===name&&(scope==='Worksheet'||p&&(scope==='Columns'||p[0]>=Math.min(a[0],b[0])&&p[0]<=Math.max(a[0],b[0]))&&(scope==='Rows'||p[1]>=Math.min(a[1],b[1])&&p[1]<=Math.max(a[1],b[1]))))selected.add(i);});selection();
  };
  function navigate(delta){if(!changes.length)return;cursor=(cursor+delta+changes.length)%changes.length;const v=changes[cursor],[n,ref]=location(v[2]);if(names.includes(n)){show(n);const p=coord(ref);if(p){panes.forEach((pane,i)=>{pane.scrollTop=layouts[i].y[p[0]-1]||0;pane.scrollLeft=layouts[i].x[p[1]-1]||0;});details(ref);return;}}document.getElementById('excel-detail').textContent=v.join(' | ');}
  document.getElementById('excel-previous').onclick=()=>navigate(-1);document.getElementById('excel-next').onclick=()=>navigate(1);
  document.getElementById('excel-warning').textContent=[...new Set([...data.before.warnings,...data.after.warnings])].join(' ');
  panes[0].style.display='none';show(name);new ResizeObserver(()=>panes.forEach((p,i)=>render(i))).observe(document.getElementById('excel-panes'));
  const form=document.getElementById('excel-action');if(form)form.onsubmit=e=>{
    if(form.dataset.restore){
      document.getElementById('excel-restore-scope').value=document.getElementById('excel-scope').value;
      document.getElementById('excel-restore-sheet').value=name;
      document.getElementById('excel-restore-range').value=document.getElementById('excel-range').value;
    }else if(!selected.size){e.preventDefault();document.getElementById('excel-detail').textContent='Select at least one change.';}
  };
})();
