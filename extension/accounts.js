/* Account discovery is independent of application adapters and never returns credential values. */
(() => {
  const visible=e=>!!e?.getClientRects().length&&getComputedStyle(e).visibility!=='hidden';
  const text=e=>([...(e?.labels||[])].map(l=>l.textContent).join(' ')+' '+(e?.getAttribute('aria-label')||'')+' '+(e?.placeholder||'')+' '+(e?.name||'')+' '+(e?.id||'')).trim();
  const caption=e=>(e.innerText||e.value||e.getAttribute('aria-label')||'').trim();
  function controls(){
    const passwords=[...document.querySelectorAll('input[type=password]')].filter(visible);
    const roots=[...new Set(passwords.map(e=>e.closest('form')||document))];
    let root=roots.length===1?roots[0]:document;
    const inputs=[...root.querySelectorAll('input')].filter(visible);
    const emails=inputs.filter(e=>e.type==='email'||['email','username'].includes(e.autocomplete)||e.matches('[data-automation-id=email]')||e.type==='text'&&/e.?mail|username|user.?id/i.test(text(e)));
    const named=box=>[...box.querySelectorAll('button,input[type=submit],[role=button]')].filter(visible).filter(e=>
      e.matches('[data-automation-id=signInSubmitButton],[data-automation-id=createAccountSubmitButton]')||
      /^(sign in|log in|login|create (an? )?(account|profile)|register|sign up|signup)$/i.test(caption(e)));
    let buttons=named(root);
    // ByteDance keeps Sign in and its agreement box beside the form, not in it, next to a link-styled "Create account" that only
    // switches forms: the nearest box around the form that holds a real button is read (and scanned) as the form.
    if(!buttons.length&&root!==document)for(let box=root.parentElement;box&&box!==document.body;box=box.parentElement){
      const beside=named(box).filter(e=>!e.matches('[class*="btn-link"]'));
      if(beside.length){root=box;buttons=beside;break;}
    }
    const workday=buttons.filter(e=>e.matches('[data-automation-id=signInSubmitButton],[data-automation-id=createAccountSubmitButton]'));
    if(workday.length)buttons=workday;
    else if(buttons.length>1){
      const submits=buttons.filter(e=>e.type==='submit'&&e.form===root);
      if(submits.length===1)buttons=submits;
    }
    return {root,emails,passwords,buttons,ambiguous:roots.length>1};
  }
  // autocomplete=one-time-code also switches off browser autofill on ordinary fields (Eightfold's Phone and City), so such a box is a
  // code only when it is code-sized or says so.
  const code=e=>e.matches('[name*=otp i]')||e.maxLength>0&&e.maxLength<=8||/\botp\b|one[- ]time|verification code|security code|passcode|authenticat/i.test(text(e));
  function codeControls(){
    const boxes=[...document.querySelectorAll('input[autocomplete=one-time-code],input[name*=otp i],input[id*=otp i],input[name=token]')].filter(e=>visible(e)&&!['hidden','checkbox','radio','submit','button'].includes(e.type)&&code(e));
    if(boxes.length!==1)return {};
    const root=boxes[0].form||document;
    const buttons=[...root.querySelectorAll('button,input[type=submit]')].filter(e=>visible(e)&&(e.type==='submit'||/^(verify|submit|continue|confirm|next|log ?in|sign in)$/i.test(caption(e))));
    return {box:boxes[0],button:buttons.length===1?buttons[0]:null};
  }
  function inspect(){
    if(/^Loading https?:\/\//i.test(document.title))return {page:'loading',signed_in:false,form_error:false};
    const {root,emails,passwords,buttons,ambiguous}=controls();
    const body=document.body?.innerText||'';
    const alerts=[...document.querySelectorAll('[role=alert],.field-error-msg,.form-error,[data-automation-id=inputError],[data-automation-id=inputAlert]')].filter(visible);
    const error=alerts.some(e=>e.textContent.trim()&&!/password must|password requirements|^\s*loading\b/i.test(e.textContent))||/account already exists|email (?:address )?(?:is )?already (?:registered|in use)|incorrect (?:email|password)|invalid (?:login|credentials)/i.test(body);
    const signed_in=[...document.querySelectorAll('a,button,[role=button]')].some(e=>visible(e)&&/^(sign out|log out|logout)$/i.test(caption(e)));
    const captchaSolved=[...document.querySelectorAll('[name=g-recaptcha-response],[name=h-captcha-response],[name=cf-turnstile-response]')].some(e=>!!e.value.trim());
    const captcha=!captchaSolved&&[...document.querySelectorAll('iframe[src*="recaptcha"],iframe[src*="hcaptcha"],iframe[src*="challenges.cloudflare.com"]')].some(e=>visible(e)&&!/[?&]size=invisible/.test(e.src));
    const fillable=[...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]),select,textarea,[role=combobox],[role=radio],[role=checkbox],button[aria-pressed]')].filter(visible).length;
    // A CAPTCHA beside the Submit of an application form with no password (InternSG) is not a sign-in step; the desktop asks for it before sending.
    if(captcha&&(passwords.length>0||fillable<3))return {page:'challenge',signed_in:false,form_error:error};
    // An authenticator code step (Careers@Gov's Google Authenticator box after its password): the desktop types the code 1Password holds.
    // Careers@Gov's code box is itself type=password (name=otp, six digits), the only one on its page.
    const codeBox=codeControls().box;
    if(codeBox)return {page:passwords.some(e=>e!==codeBox)?'challenge':'otp',signed_in:false,form_error:error};
    if(!passwords.length){
      if([...document.querySelectorAll('button,a')].filter(e=>visible(e)&&/^sign in with email$/i.test(caption(e))).length===1)return {page:'email_choice',signed_in:false,form_error:error};
      // A sign-in dialog without a password box is a sign-in you complete yourself: email first (Eightfold's on Qualcomm), or only
      // "Sign in using Microsoft/Google/…" buttons (Microsoft's).
      if([...document.querySelectorAll('[role=dialog],[aria-modal=true]')].some(d=>visible(d)&&[...d.querySelectorAll('h1,h2,h3')].some(h=>/^(sign in|log in)$/i.test(h.innerText.trim()))&&
        ([...d.querySelectorAll('input')].some(e=>visible(e)&&/e-?mail/i.test(text(e)+' '+e.type))||[...d.querySelectorAll('button,a')].some(e=>visible(e)&&/^(sign in|log in|continue) (using|with) /i.test(caption(e))))))
        return {page:'ambiguous',signed_in:false,form_error:error};
      // An application form can say "Background checks may include verification" (seen on Ashby); a check-your-email page has next to nothing to fill.
      // ponytail: "at most a search box and a language picker" stands in for "not a form"; a verification page with a form on it would need its own signal.
      if(fillable<3&&/(?:check|sent|send|verify|confirm|activate)[\s\S]{0,100}(?:verification|activation|verify your|confirm your|email address)|(?:verification|activation) (?:email|code)|verify your (?:email|account)/i.test(body))
        return {page:'verification',signed_in:false,form_error:error};
      if(/account (?:has been |was |is )?(?:successfully )?created|registration (?:is )?(?:successful|complete)/i.test(body))
        return {page:'created',signed_in,form_error:error};
      return {page:'',signed_in,form_error:error};
    }
    if(ambiguous||!emails.length||buttons.length!==1)return {page:'ambiguous',signed_in:false,form_error:error};
    const create=passwords.length>1||/create|register|sign ?up/i.test(caption(buttons[0]))||buttons[0].matches('[data-automation-id=createAccountSubmitButton]');
    if(!create&&(passwords.length!==1||emails.length!==1))return {page:'ambiguous',signed_in:false,form_error:error};
    if(create&&emails.length>1&&emails.slice(1).some(e=>!/confirm|retype|repeat|again|verify/i.test(text(e))))return {page:'ambiguous',signed_in:false,form_error:error};
    const container=root===document?document.body:root;
    const rules=(container.innerText+' '+container.textContent).replace(/\s+/g,' ');
    const minimum=Math.max(...passwords.map(e=>e.minLength>0?e.minLength:0),Number(rules.match(/(?:at least|minimum(?: of)?|between)\s*(\d+)\s*(?:and|characters)/i)?.[1]||0));
    const maxima=[...passwords.map(e=>e.maxLength>0?e.maxLength:64),Number(rules.match(/(?:no (?:longer|more) than|not (?:be )?longer than|maximum(?: length)?(?: of)?|at most)\s*(\d+)\s*characters/i)?.[1]||64)];
    return {page:create?'create':'sign_in',signed_in,form_error:error,action:buttons[0].form?.action||'',policy:{minimum,maximum:Math.min(...maxima),symbols:!/no (?:special characters|symbols)|only (?:letters|alphanumeric)/i.test(rules),upper:/upper[ -]?case/i.test(rules),lower:/lower[ -]?case/i.test(rules),digit:/at least (?:one|1) (?:number|digit)/i.test(rules)&&!/(?:number|digit) or/i.test(rules),symbol:/at least (?:one|1) (?:special|symbol|punctuation)/i.test(rules)}};
  }
  function open(kind){
    // Workday's own link beside the form; its header also shows a "Sign In" button (seen on UOB), which made the caption match ambiguous.
    const own=[...document.querySelectorAll(`[data-automation-id=${kind==='create'?'createAccountLink':'signInLink'}]`)].filter(visible);
    if(own.length===1){own[0].click();return true;}
    // A sign-in chooser (Google, LinkedIn or email; seen on Scoot's Workday) beside the header's own "Sign In" button: email is the way in.
    const email=kind==='create'?[]:[...document.querySelectorAll('button,a')].filter(e=>visible(e)&&/^sign in with email$/i.test(caption(e)));
    if(email.length===1){email[0].click();return true;}
    const names=kind==='create'?/^(create (an? )?(account|profile)|register|sign up|signup)$/i:/^(sign in(?: with email)?|log in|login|please sign in)$/i;
    const links=[...document.querySelectorAll('a,button,[role=button]')].filter(e=>visible(e)&&names.test(caption(e))&&!e.matches('[data-automation-id=signInSubmitButton],[data-automation-id=createAccountSubmitButton]'));
    if(links.length!==1)return false;
    links[0].click();return true;
  }
  globalThis.internAccount={controls,codeControls,inspect,open};
})();
