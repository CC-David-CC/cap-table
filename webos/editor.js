// Prepare a whole native frame before replacing the active document. The store's
// journal, route listeners, attachment URLs and pending work belong to that frame.
window.mountJsonProject({app:'cap-table',version:1,async prepare(doc,identity){
  const frame=document.createElement('iframe');
  frame.hidden=true;frame.title='Cap Table workspace';frame.dataset.nativeProject='';
  const ready=new Promise((resolve,reject)=>{
    frame.onload=resolve;frame.onerror=()=>reject(Error('Could not load Cap Table.'));
  });
  frame.src='./native.html';
  document.body.append(frame);
  try{
    await ready;
    const app=await frame.contentWindow.prepareCapTable(doc,identity,window.projectAttachments);
    return {activate(change){frame.hidden=false;app.activate(change);},snapshot:app.snapshot,dispose(){frame.remove();}};
  }catch(error){frame.remove();throw error;}
}});
