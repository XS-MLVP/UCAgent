/** Keep escalation above both tabs. Dialogs pin the issue and revision seen when opened. */
(() => {
  const strip=document.getElementById('attention');
  const names={details:'Details',resume:'Resume',reply:'Reply',grant:'Add budget',review:'Review'};
  const node=(tag,text)=>{
    const element=document.createElement(tag);
    if(text!==undefined)element.textContent=text;
    return element;
  };
  function inspect(state,issue,action){
    const dialog=node('dialog'),form=node('form'),error=node('div');
    dialog.id='attention-dialog';error.setAttribute('role','alert');
    const evidence=[issue.summary,issue.next_action,...(issue.checks||[]).map(check=>
      [check.kind,check.value,check.satisfied===true?'Met':check.satisfied===false?'Unmet':'Unverified'].join(' · ')),
      ...(issue.evidence||[]).map(item=>[item.tool,item.outcome,item.id].join(' · '))];
    if(issue.budget)evidence.push(issue.budget.dimension+' · '+issue.budget.used+' / '+issue.budget.limit);
    form.append(node('strong',names[action]+' · '+issue.kind),node('pre',evidence.join('\n')));
    const message=node('textarea'),fields=[];
    if(action==='grant'){
      for(const [key,value] of Object.entries(state.recovery.suggested_grant)){
        const input=node('input');input.type='number';input.min=0;input.step=1;input.value=value;input.name=key;
        const label=node('label','Additional '+key.replaceAll('_',' '));label.append(input);form.append(label);fields.push(input);
      }
    }
    if(action!=='details'){
      message.placeholder=action==='review'?'Review notes':'Reply or resolution';
      message.required=action==='reply';
      const confirm=node('button',action==='review'?'Approve and resume':'Apply and resume');
      form.append(message,error,confirm);
      form.onsubmit=async event=>{
        event.preventDefault();
        const grant=Object.fromEntries(fields.filter(field=>field.valueAsNumber>0).map(field=>[field.name,field.valueAsNumber]));
        if(action==='grant'&&!Object.keys(grant).length){error.textContent='Enter a positive addition.';return;}
        confirm.disabled=true;
        try{
          const payload={action,issue_id:issue.id,expected_revision:state.control_revision,client_id:state.client_id,
            message:message.value.trim(),grant,session_id:_commandSession};
          await apiFetch(new URL('api/runtime/recover',location.href).pathname,{
            method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
          dialog.close();await fetchRuntimeStatus();
        }catch(e){error.textContent=e.message;confirm.disabled=false;}
      };
    }
    const close=node('button','Close');close.type='button';close.onclick=()=>dialog.close();
    form.append(close);dialog.append(form);dialog.onclose=()=>dialog.remove();
    document.body.append(dialog);dialog.showModal();
  }
  window.renderAttention=state=>{
    const sub=state.agent_role==='sub';
    const issue=state.recovery?.issue||state.issue;
    strip.hidden=!issue;strip.replaceChildren();
    if(!issue)return;
    strip.append(node('span',issue.summary));
    for(const action of ['details',...(sub||state.readonly?[]:state.recovery.actions)]){
      const button=node('button',names[action]);
      button.onclick=()=>inspect(state,issue,action);
      strip.append(button);
    }
    if(window.agentNavigation){
      const link=node('a',sub?'Open Super':'Open Global');
      link.href=sub?agentNavigation.superUrl:agentNavigation.root;strip.append(link);
    }
  };
})();
