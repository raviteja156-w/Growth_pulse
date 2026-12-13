/* Sign-up: the server reads the identity card and this fills only fields that are still empty (or were filled by an earlier scan). The person checks and submits. */
function L(s){return (window.L10N||{})[s]||s}
document.querySelectorAll('form[data-scan]').forEach(function(f){
 var inp=f.querySelector('input[name=id_card]'),note=f.querySelector('.scan-note');if(!inp||!note)return;
 function say(c,t){note.className='scan-note text-sm '+c;note.textContent=t}
 inp.addEventListener('change',function(){
  if(!inp.files.length)return;
  var d=new FormData();d.append('id_card',inp.files[0]);d.append('kind',f.dataset.kind||'student');say('reading',L('Reading your card…'));
  fetch('/signup/scan',{method:'POST',body:d,credentials:'same-origin'}).then(function(r){return r.json()}).then(function(j){
   say(j.error?'text-rose-300':'acc',L(j.error||j.note||''));
   Object.keys(j.fields||{}).forEach(function(k){var e=f.querySelector('[name='+k+']');
    if(e&&!e.disabled&&(!e.value||e.dataset.auto)){e.value=j.fields[k];e.dataset.auto='1';e.classList.add('filled')}})
  }).catch(function(){say('',L('The card could not be read right now. Please type your details; you can still submit.'))})
 });
 f.addEventListener('input',function(e){delete e.target.dataset.auto;e.target.classList.remove('filled')})
});
