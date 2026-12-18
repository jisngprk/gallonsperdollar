
document.addEventListener('DOMContentLoaded',()=>{
 const q=document.getElementById('filter-q'),sel=document.getElementById('filter-type');
 function apply(){const s=(q?q.value:'').toLowerCase(),t=sel?sel.value:'';
  document.querySelectorAll('tbody tr[data-search]').forEach(tr=>{
   tr.style.display=(!s||tr.dataset.search.includes(s))&&(!t||tr.dataset.type===t)?'':'none';});}
 if(q)q.addEventListener('input',apply); if(sel)sel.addEventListener('change',apply);
 document.querySelectorAll('th[data-sort]').forEach(th=>{th.style.cursor='pointer';th.title='Sort';
  th.addEventListener('click',()=>{const i=[...th.parentNode.children].indexOf(th);
   const tb=th.closest('table').querySelector('tbody');const rows=[...tb.rows];
   const dir=th.dataset.dir==='asc'?-1:1;th.dataset.dir=dir===1?'asc':'desc';
   rows.sort((a,b)=>{const x=a.cells[i].dataset.v||a.cells[i].textContent,y=b.cells[i].dataset.v||b.cells[i].textContent;
    const nx=parseFloat(x),ny=parseFloat(y);
    return (!isNaN(nx)&&!isNaN(ny)?nx-ny:String(x).localeCompare(String(y)))*dir;});
   rows.forEach(r=>tb.appendChild(r));});});
});
