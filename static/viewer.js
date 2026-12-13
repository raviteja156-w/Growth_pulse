/* Faculty: opens pictures, PDFs and documents on top of the page (no download). Any link with data-view="/faculty/view/..." uses it. */
(function(){
var L=function(s){return (window.L10N||{})[s]||s},box=document.getElementById('fv'),last=null,zoom=1;if(!box)return;
var body=box.querySelector('.fv-body'),pad=box.querySelector('.fv-pad'),name=box.querySelector('.fv-name'),pct=box.querySelector('.fv-pct'),down=box.querySelector('.fv-down'),tools=box.querySelectorAll('.fv-z');
function note(t){var p=document.createElement('p');p.className='fv-note';p.textContent=t;return p}
function set(z,cx,cy){var old=zoom;zoom=Math.min(5,Math.max(.5,z));var r=body.getBoundingClientRect(),x=(cx==null?r.width/2:cx-r.left),y=(cy==null?r.height/2:cy-r.top),sx=(body.scrollLeft+x)/old,sy=(body.scrollTop+y)/old;
 pad.style.setProperty('--z',zoom);pct.textContent=Math.round(zoom*100)+'%';body.scrollLeft=sx*zoom-x;body.scrollTop=sy*zoom-y}
function pic(src,alt,lazy){var i=document.createElement('img');i.alt=alt;i.draggable=false;if(lazy)i.loading='lazy';i.onerror=function(){i.replaceWith(note(L('The file could not be opened. It may have been deleted already.')))};i.src=src;return i}
function close(){if(box.hidden)return;box.hidden=true;pad.textContent='';document.body.style.overflow='';if(last)last.focus()}
function open(a){
 last=a;box.hidden=false;document.body.style.overflow='hidden';pad.className='fv-pad';pad.textContent='';pad.appendChild(note(L('Opening the file…')));name.textContent=a.dataset.name||'';down.hidden=true;zoom=1;set(1);box.querySelector('.fv-x').focus();
 fetch(a.dataset.view,{credentials:'same-origin',headers:{'Accept':'application/json'}}).then(function(r){if(!r.ok||r.redirected)throw 0;return r.json()}).then(function(j){
  if(box.hidden||last!==a)return;
  pad.textContent='';name.textContent=j.name;if(j.down){down.hidden=false;down.href=j.down}
  var z=j.type==='image'||j.type==='pages';tools.forEach(function(b){b.hidden=!z&&j.type!=='text'});
  if(j.type==='image')pad.appendChild(pic(j.src,j.name));
  else if(j.type==='pages')for(var n=0;n<j.n;n++){var f=document.createElement('figure');f.appendChild(pic(j.page+n,L('Page')+' '+(n+1),n>1));if(j.n>1){var c=document.createElement('figcaption');c.textContent=L('Page')+' '+(n+1)+' / '+j.total;f.appendChild(c)}pad.appendChild(f)}
  else if(j.type==='frame'){var fr=document.createElement('iframe');fr.src=j.src;fr.title=j.name;pad.className='fv-pad full';pad.appendChild(fr)}
  else if(j.type==='text'){pad.appendChild(note(L('Only the text of this file is shown here. Pictures and layout are in the original file.')));var t=document.createElement('div');t.className='fv-text';t.textContent=j.text;pad.appendChild(t)}
  else pad.appendChild(note(L('This type of file cannot be shown here. You can download it.')));
 }).catch(function(){pad.textContent='';pad.appendChild(note(L('The file could not be opened. It may have been deleted already.')))})}
document.addEventListener('click',function(e){var a=e.target.closest&&e.target.closest('[data-view]');if(a&&!e.ctrlKey&&!e.metaKey){e.preventDefault();open(a)}});
box.querySelector('.fv-x').onclick=close;box.querySelector('[data-z="+"]').onclick=function(){set(zoom*1.25)};box.querySelector('[data-z="-"]').onclick=function(){set(zoom/1.25)};pct.onclick=function(){set(1)};
body.addEventListener('click',function(e){if(e.target===body)close()});
document.addEventListener('keydown',function(e){if(box.hidden)return;if(e.key==='Escape')close();else if(e.key==='+'||e.key==='=')set(zoom*1.25);else if(e.key==='-')set(zoom/1.25);
 else if(e.key==='Tab'){var f=Array.prototype.filter.call(box.querySelectorAll('button,a'),function(x){return !x.hidden}),i=f.indexOf(document.activeElement);e.preventDefault();f[(i+(e.shiftKey?f.length-1:1))%f.length].focus()}});
body.addEventListener('dblclick',function(e){set(zoom>1.4?1:2,e.clientX,e.clientY)});
body.addEventListener('wheel',function(e){if(e.ctrlKey){e.preventDefault();set(zoom*(e.deltaY<0?1.15:1/1.15),e.clientX,e.clientY)}},{passive:false});
/* two fingers on a phone: zoom; mouse: drag the enlarged picture */
var pinch=0,start=1;function dist(t){return Math.hypot(t[0].clientX-t[1].clientX,t[0].clientY-t[1].clientY)}
body.addEventListener('touchstart',function(e){if(e.touches.length===2){pinch=dist(e.touches);start=zoom}},{passive:true});
body.addEventListener('touchmove',function(e){if(e.touches.length===2&&pinch){e.preventDefault();set(start*dist(e.touches)/pinch,(e.touches[0].clientX+e.touches[1].clientX)/2,(e.touches[0].clientY+e.touches[1].clientY)/2)}},{passive:false});
body.addEventListener('touchend',function(){pinch=0});
var drag=null;body.addEventListener('mousedown',function(e){if(e.target.tagName==='IMG'){drag=[e.clientX,e.clientY,body.scrollLeft,body.scrollTop];e.preventDefault()}});
window.addEventListener('mousemove',function(e){if(drag){body.scrollLeft=drag[2]-(e.clientX-drag[0]);body.scrollTop=drag[3]-(e.clientY-drag[1])}});window.addEventListener('mouseup',function(){drag=null});
})();
