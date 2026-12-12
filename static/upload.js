/* File boxes: previews + size check; forms with class "upform": progress bar while sending. No library. */
(function(){
function kb(n){return n>1048576?(n/1048576).toFixed(1)+' MB':Math.max(1,Math.round(n/1024))+' KB'}
document.addEventListener('change',function(e){
 var inp=e.target;if(!inp.classList||!inp.classList.contains('upfile'))return;
 var box=inp.closest('.upbox'),list=box.querySelector('.uplist'),max=+box.dataset.max||5,bad='';list.textContent='';
 Array.prototype.forEach.call(inp.files,function(f){
  var d=document.createElement('div');d.className='upitem';
  if(f.type.indexOf('image/')===0){var im=document.createElement('img');im.alt='';im.src=URL.createObjectURL(f);im.onload=function(){URL.revokeObjectURL(im.src)};d.appendChild(im)}
  else{var x=document.createElement('span');x.className='tfx';x.textContent=(f.name.split('.').pop()||'file').toUpperCase().slice(0,4);d.appendChild(x)}
  var t=document.createElement('span');t.textContent=f.name+' · '+kb(f.size);d.appendChild(t);list.appendChild(d);if(f.size>max*1048576)bad=f.name});
 if(bad){list.textContent=bad+' is larger than '+max+' MB. Choose a smaller file.';inp.value=''}
});
document.addEventListener('submit',function(e){
 var f=e.target;if(!f.classList||!f.classList.contains('upform')||e.defaultPrevented||!window.FormData)return;
 var has=Array.prototype.some.call(f.querySelectorAll('input[type=file]'),function(i){return i.files&&i.files.length});if(!has)return;
 e.preventDefault();var fd=new FormData(f);if(e.submitter&&e.submitter.name)fd.append(e.submitter.name,e.submitter.value);
 var p=f.querySelector('.upbar');if(!p){p=document.createElement('div');p.className='upbar';p.innerHTML='<i></i><span role="status"></span>';f.appendChild(p)}
 var b=p.querySelector('i'),t=p.querySelector('span'),btns=f.querySelectorAll('button');btns.forEach(function(x){x.disabled=true});
 function fail(m){t.textContent=m;b.style.width='0';btns.forEach(function(x){x.disabled=false})}
 var x=new XMLHttpRequest();x.open('POST',f.getAttribute('action')||location.href);
 x.upload.onprogress=function(ev){if(ev.lengthComputable){var n=Math.round(ev.loaded*100/ev.total);b.style.width=n+'%';t.textContent=n<100?'Uploading '+n+'%':(f.dataset.work||'Uploaded. Please wait…')}};
 x.onerror=function(){fail('The upload was interrupted. Check your connection and try again.')};
 x.onload=function(){
  if(x.status===413)return fail('The file is too large.');
  if(x.status===429)return fail('Too many requests. Wait a minute and try again.');
  if(x.status>=500)return fail('Something went wrong. Please try again.');
  if(x.responseURL)history.replaceState(null,'',x.responseURL+(f.dataset.hash||''));
  document.open();document.write(x.responseText);document.close()};
 x.send(fd)
});
})();
