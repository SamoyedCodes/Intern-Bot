"""ApplicationEngine on Workday fixture pages: its dropdowns, prompts, dates, rows and résumé receipts."""
import pytest

from core.automation.engine import ApplicationEngine
from core.automation.extension_bridge import ExtensionBridge
from core.automation.fields import FormField
from core.automation.models import ApplicantProfile, ApplicationRun, ApprovedAnswer, Education, Experience, Language
from tests.support import FIXTURES, apply, open_fixture, prepare, profile_for, record_commands


async def test_workday_repeated_rows_resume_and_flag_extra_rows(context, store):
    page = await open_fixture(context, 'workday', (FIXTURES / 'workday-rows.html').read_text())
    profile = ApplicantProfile(
        experience=[Experience(job_title='Engineer', employer='Fictional One', description='Built examples'),
                    Experience(job_title='Intern', employer='Fictional Two', description='Tested examples')],
        education=[Education(school='Fictional College', gpa='3.8'), Education(school='Second College', gpa='3.9')])
    run = ApplicationRun(job_url=page.url, auto_advance=False)
    bridge, engine = ExtensionBridge(page, run.id), ApplicationEngine(store)
    await engine.start(run, profile, bridge)
    assert len(run.fields) == 10 and all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert {f.row for f in run.fields.values()} == {0, 1}
    await engine.resume(run, profile, bridge)
    assert await page.locator('[data-automation-id^="workExperience-"]').count() == 2
    assert await page.locator('[data-automation-id^="education-"]').count() == 2
    assert len(run.fields) == 10 and all(f.disposition == 'verified' for f in run.fields.values())
    await page.evaluate("addRow('experience')")
    await engine.resume(run, profile, bridge)
    assert run.status == 'needs_input' and not run.submission_attempted
    assert any('extra row' in i.message for i in run.interventions)
    assert not await page.evaluate('Boolean(window.advanced)')


WORKDAY_LANGUAGES = '''<div data-automation-id="myExperiencePage"><h2>My Experience</h2>
<div role="group" aria-labelledby="Languages-section"><h3 id="Languages-section">Languages</h3>
<button type="button" aria-label="Add Language" onclick="addLanguage()">Add Language</button></div>
<button type="button" data-automation-id="bottom-navigation-next-button">Next</button></div>
<script>
function addLanguage(){
    const row=document.createElement('div'); row.setAttribute('role','group');row.setAttribute('aria-labelledby','Languages-1-panel');
    row.innerHTML='<label id="language-label">Language</label><button type="button" name="language" data-automation-id="language" aria-labelledby="language-label" aria-haspopup="listbox" aria-controls="choices" onclick="openChoices(this)">Select One</button><label>I am fluent in this language<input type="checkbox" data-automation-id="nativeLanguage"></label>';
    document.querySelector('[aria-labelledby="Languages-section"]').append(row);
}
function openChoices(button){
    if(document.querySelector('#choices'))return;
    const popup=document.createElement('div');popup.dataset.automationWidget='wd-popup';popup.dataset.automationActivepopup='true';
    popup.innerHTML='<ul id="choices" role="listbox"><li role="option">English</li><li role="option">French</li></ul>';
    popup.querySelectorAll('li').forEach(e=>e.onclick=()=>{button.textContent=e.textContent;popup.remove()});document.body.append(popup);
}
</script>'''


async def test_workday_language_dropdown_and_fluency_checkbox(context, store):
    page = await open_fixture(context, 'workday', WORKDAY_LANGUAGES)
    profile = ApplicantProfile(language_proficiency=[Language(language='English', fluent=True)])
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), profile)
    assert len(run.fields) == 2 and all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert await page.get_by_role('button', name='Language', exact=True).inner_text() == 'English'
    assert await page.locator('input[type=checkbox]').is_checked()


WORKDAY_YEAR = '''<div data-automation-id="myExperiencePage"><h2>Application Questions</h2>
<div data-automation-id="formField-year"><label id="year-label">Year of Study</label>
<button type="button" aria-labelledby="year-label" aria-haspopup="listbox" aria-controls="year-choices" onclick="openChoices(this)">Select One</button></div>
<button type="button" data-automation-id="bottom-navigation-next-button">Next</button></div>
<script>
function openChoices(button){
    if(document.querySelector('#year-choices'))return;
    const popup=document.createElement('div');popup.dataset.automationWidget='wd-popup';popup.dataset.automationActivepopup='true';
    popup.innerHTML='<ul id="year-choices" role="listbox"><li role="option">Year 1</li><li role="option">Year 2</li></ul>';
    popup.querySelectorAll('li').forEach(e=>e.onclick=()=>{button.textContent=e.textContent;popup.remove()});document.body.append(popup);
}
</script>'''


async def test_a_resumed_workday_dropdown_holding_an_option_id_is_not_a_conflict(context, store):
    # Once saved, Workday sets the dropdown button's value to the option's internal ID while it still shows the label.
    page = await open_fixture(context, 'workday', WORKDAY_YEAR)
    store.save_answer(ApprovedAnswer(question='Year of Study', value='Year 2', scope='global', origin='ai'))
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), ApplicantProfile())
    button = page.get_by_role('button', name='Year of Study')
    assert await button.inner_text() == 'Year 2', run.interventions
    await button.evaluate("e => e.value = '0e6f215273e20188b807ee855a18819c'")
    run = await ApplicationEngine(store).resume(store.get_run(run.id), ApplicantProfile(), ExtensionBridge(page, run.id))
    assert not any(i.kind == 'conflict' for i in run.interventions), run.interventions
    assert all(f.disposition == 'verified' for f in run.fields.values()), run.interventions


WORKDAY_SPEAKING = '''<div data-automation-id="myExperiencePage"><h2>My Experience</h2>
<div role="group" aria-labelledby="Languages-section"><h3 id="Languages-section">Languages</h3>
<button type="button" aria-label="Add Language" onclick="addLanguage()">Add Language</button></div>
<button type="button" data-automation-id="bottom-navigation-next-button">Next</button></div>
<script>
const choices={language:['English','French'],speaking:['Select One','1 - Slight','2 - Fair','3 - Fluent']};
function addLanguage(){
    const row=document.createElement('div'); row.setAttribute('role','group');row.setAttribute('aria-labelledby','Languages-1-panel');
    row.innerHTML='<label id="language-label">Language</label><button type="button" name="language" data-automation-id="language" aria-labelledby="language-label" aria-haspopup="listbox" aria-controls="language-choices" onclick="toggle(this)">Select One</button>'
        +'<label id="speaking-label">Speaking</label><button type="button" data-automation-id="languageProficiency-0" aria-labelledby="speaking-label" aria-haspopup="listbox" aria-required="true" aria-controls="speaking-choices" onclick="toggle(this)">Select One</button>';
    document.querySelector('[aria-labelledby="Languages-section"]').append(row);
}
function toggle(button){
    const id=button.getAttribute('aria-controls'), open=document.getElementById(id);
    if(open){open.parentElement.remove();return;}
    const popup=document.createElement('div');popup.dataset.automationWidget='wd-popup';popup.dataset.automationActivepopup='true';
    popup.innerHTML=`<ul id="${id}" role="listbox">`+choices[id.split('-')[0]].map(c=>`<li role="option"${c==='Select One'?' id="select-one"':''}>${c}</li>`).join('')+'</ul>';
    popup.querySelectorAll('li').forEach(e=>e.onclick=()=>{button.textContent=e.textContent;popup.remove()});
    button.onkeydown=event=>{if(event.key==='Escape')popup.remove()};
    document.body.append(popup);
}
</script>'''


# 'Fluent' is outside the adapter's proficiency scale, so it clicks "Select One"; '' leaves the dropdown untouched.
@pytest.mark.parametrize('proficiency', ['Fluent', ''])
async def test_workday_dropdown_lists_options_and_selects_the_approved_choice(context, store, proficiency):
    page = await open_fixture(context, 'workday', WORKDAY_SPEAKING)
    profile = ApplicantProfile(language_proficiency=[Language(language='English', proficiency=proficiency)])
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), profile)
    request = next(i for i in run.interventions if i.question == 'Speaking — English')  # Named for its row.
    assert request.options == ['1 - Slight', '2 - Fair', '3 - Fluent']
    store.save_answer(ApprovedAnswer(question='Speaking — English', value='2 - Fair', scope_key=run.id))
    run = await apply(store, page, run, profile)
    assert all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert not any(i.question for i in run.interventions), run.interventions
    assert await page.locator('[data-automation-id="languageProficiency-0"]').inner_text() == '2 - Fair'


WORKDAY_PROMPT = '''<div data-automation-id="myExperiencePage"><h2>My Experience</h2>
<div data-automation-id="formField-fieldOfStudy"><label for="study">Field of Study</label>
<div data-automation-id="multiselectInputContainer"><ul role="listbox"></ul>
<input id="study" data-uxi-widget-type="selectinput" data-uxi-multiselect-id="study-prompt" onkeydown="if(event.key==='Enter')search(this.value);if(event.key==='Escape')closeResults()"></div></div>
<button type="button" data-automation-id="bottom-navigation-next-button">Next</button></div>
<script>
const categories=['Computer'], fields=['Accounting','Computer Engineering','Computer Science'];
const closeResults=()=>document.querySelector('[data-associated-widget]')?.remove();
// Like Workday, results come from the server only after Enter; a category opens a nested list instead of selecting.
function search(query){
    const found=list=>list.filter(f=>f.toLowerCase().includes(query.toLowerCase()));
    setTimeout(()=>{
        closeResults();
        const popup=document.createElement('div');popup.dataset.associatedWidget='study-prompt';
        popup.innerHTML='<div data-automation-id="activeListContainer"><div role="presentation">'
            +found(categories).map(c=>`<div role="option" onclick="window.categoryOpened=true"><div data-automation-id="promptOption">${c}</div></div>`).join('')
            +found(fields).map(f=>`<div role="option"><div><input type="radio" onclick="pick('${f}')"></div><div data-automation-id="promptOption">${f}</div></div>`).join('')+'</div></div>';
        document.body.append(popup);
    },200);
}
function pick(value){
    document.querySelector('[data-automation-id="multiselectInputContainer"] ul').innerHTML=`<li data-automation-id="menuItem"><div data-automation-id="selectedItem"><div data-automation-id="promptOption">${value}</div></div></li>`;
    document.getElementById('study').value='';closeResults();
}
</script>'''


async def test_workday_prompt_searches_the_answer_and_selects_only_an_exact_result(context, store):
    page = await open_fixture(context, 'workday', WORKDAY_PROMPT)
    run = ApplicationRun(job_url=page.url, auto_advance=False)
    answer = ApprovedAnswer(question='Field of Study', value='Computer', scope_key=run.id)
    store.save_answer(answer)
    run = await apply(store, page, run, ApplicantProfile())
    # 'Computer' exactly names only a category, so nothing is clicked and the search's choices are offered instead.
    request = next(i for i in run.interventions if i.question == 'Field of Study')
    assert request.options == ['Computer Engineering', 'Computer Science']
    assert not await page.locator('[data-automation-id="selectedItem"]').count()
    assert not await page.evaluate('window.categoryOpened')
    store.save_answer(answer.model_copy(update={'value': 'Computer Science'}))
    run = await apply(store, page, run, ApplicantProfile())
    assert all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert await page.locator('[data-automation-id="selectedItem"]').all_inner_texts() == ['Computer Science']


async def test_workday_fills_singapore_eligibility_citizenship_and_nationality(context, store):
    page = await open_fixture(context, 'workday', '''<form>
        <label>Are you legally authorized to work in Singapore?<select id=authorized required>
            <option value="">Select One</option><option>Yes</option><option>No</option></select></label>
        <label>Country of citizenship<select id=citizenship required>
            <option value="">Select One</option><option>Singapore</option><option>Malaysia</option></select></label>
        <label>Nationality<input id=nationality required></label>
        </form>''')
    profile = ApplicantProfile(citizenship='Malaysia', nationality='Malaysian')
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), profile)
    assert run.fields and all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert await page.locator('#authorized').input_value() == 'Yes'
    assert await page.locator('#citizenship').input_value() == 'Malaysia'
    assert await page.locator('#nationality').input_value() == 'Malaysian'
    assert not run.submission_attempted


async def test_an_unlisted_degree_or_open_search_popup_does_not_stop_the_workday_resume_upload(context, store, tmp_path, monkeypatch):
    monkeypatch.setattr(ApplicationEngine, 'SECTION_POLLS', 100)  # Outlasts the popup wait's 5 s deadline.
    resume = tmp_path / 'resume.pdf'
    resume.write_bytes(b'%PDF fictional resume')
    page = await open_fixture(context, 'workday', '''<div data-automation-id="myExperiencePage"><h2>My Experience</h2>
<div role="group" aria-labelledby="Education-section"><h3 id="Education-section">Education</h3>
<div role="group" aria-labelledby="Education-1-panel"><label>School or University<input data-automation-id="school"></label>
<div data-automation-id="formField-fieldOfStudy"><label>Field of Study<input data-uxi-widget-type="selectinput" data-uxi-multiselect-id="m1"
 onkeydown="if(event.key==='Enter'){window.searched=true;window.searchPrevented=event.defaultPrevented}"
 onclick="if(!document.querySelector('[data-associated-widget=m1]'))document.body.insertAdjacentHTML('beforeend','<div data-associated-widget=m1><div data-automation-id=activeListContainer><div role=presentation>All</div></div></div>')"></label></div></div></div>
<div role="group" aria-labelledby="Resume/CV-section"><h3 id="Resume/CV-section">Resume/CV</h3><label>Resume<input type=file></label></div></div>''')
    # Workday's degree lookup only knows its own labels, such as "Bachelor's"; Keppel's search popup stays open after a search.
    profile = ApplicantProfile(resume_path=str(resume), education=[Education(school='Example University', degree='Bachelor of Science (Honours)', major='Data Science')])
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), profile)
    assert await page.locator('input[type=file]').evaluate('e => e.files[0]?.name') == 'resume.pdf'
    assert await page.evaluate('window.searched && window.searchPrevented')
    assert not any('keyboard activation' in i.message for i in run.interventions)


@pytest.mark.parametrize('existing', ['', 'Existing employer'])
async def test_workday_native_profile_fields_do_not_wait_for_a_stalled_picker(context, store, existing):
    from core.automation.models import Experience
    html = f'''<div data-automation-id="myExperiencePage"><div data-intern-group="experience"><div data-intern-row>
    <label>Company<input value="{existing}"></label><label>Job Title<input></label>
    <label>I currently work here<input type="checkbox"></label></div></div>
    <button type="button" aria-haspopup="listbox">Unavailable picker</button></div>'''
    profile = ApplicantProfile(experience=[Experience(employer='Fictional Co', job_title='Engineer', current=True)])
    page = await open_fixture(context, 'workday', html)
    bridge, _, _, _, _ = await prepare(page, store, 'workday', profile)
    # No adapter start: an unrelated pending picker cannot hold these known native facts hostage.
    assert await page.get_by_label('Company', exact=True).input_value() == (existing or 'Fictional Co')
    assert await page.get_by_label('Job Title', exact=True).input_value() == ('' if existing else 'Engineer')
    assert await page.get_by_label('I currently work here', exact=True).is_checked() == (not existing)
    fields = (await bridge.command('scan')).fields
    assert {f.row for f in fields if f.group=='experience'} == ({1} if existing else {0})


@pytest.mark.parametrize('reprepare', [False, True])
# ASML's Workday names the section "Resume (Required) and Cover Letter".
@pytest.mark.parametrize('section', ['Resume/CV', 'Resume-(Required)-and-Cover-Letter'])
async def test_workday_cleared_file_input_keeps_digest_only_for_the_original_receipt(context, store, tmp_path, reprepare, section):
    import hashlib
    resume = tmp_path / 'resume.pdf'
    resume.write_bytes(b'fixture resume bytes')
    html = f'''<div data-automation-id="myExperiencePage"><div role="group" aria-labelledby="{section}-section">
    <h4 id="{section}-section">Resume/CV</h4><input type=file onchange="this.files=new DataTransfer().files;window.finishUpload=()=>this.insertAdjacentHTML('afterend',`<div data-automation-id='file-upload-item'><span data-automation-id='file-upload-item-name'>resume.pdf</span><div data-automation-id='ariaLiveMessage' role='alert'>resume.pdf successfully uploaded</div><span data-automation-id='file-upload-successful'>Successfully Uploaded!</span></div>`)"></div></div>'''
    page = await open_fixture(context, 'workday', html)
    profile = ApplicantProfile(resume_path=str(resume))
    bridge, _, _, _, config = await prepare(page, store, 'workday', profile)
    await bridge.command('start')
    await page.wait_for_function('typeof window.finishUpload === "function"')
    [pending] = (await bridge.command('scan')).fields
    assert pending.file_digest == ''
    await page.evaluate('window.finishUpload()')
    await page.locator('[data-automation-id=file-upload-successful]').wait_for()
    [field] = (await bridge.command('scan')).fields
    digest = hashlib.sha256(resume.read_bytes()).hexdigest()
    assert field.file_digest == digest and not field.invalid
    assert (await bridge.command('snapshot')).errors == 0
    # Review pages may announce an upload without displaying the editing receipt's success icon.
    await page.locator('[data-automation-id=file-upload-successful]').evaluate('e=>{window.uploadSuccess=e;e.remove()}')
    assert (await bridge.command('snapshot')).errors == 0
    await page.locator('[data-automation-id=file-upload-item]').evaluate('e=>e.append(window.uploadSuccess)')
    assert await page.locator('input[type=file]').evaluate('e=>e.files.length') == 0
    # A new runtime on resume must preserve proof for the unchanged accepted receipt.
    if reprepare:
        [field] = (await bridge.command('prepare', config)).fields
        assert field.file_digest == digest
    # A replacement attachment with the same name is not the file we uploaded.
    await page.locator('[data-automation-id=file-upload-item]').evaluate('e=>e.replaceWith(e.cloneNode(true))')
    [field] = (await bridge.command('scan')).fields
    assert field.file_digest == ''


async def test_workday_route_normalization_rebinds_before_continuing(context, store):
    html = (FIXTURES / 'workday.html').read_text().replace('>Next</button>', '>Submit</button>')
    page = await open_fixture(context, 'workday', html)
    run = ApplicationRun(job_url=page.url)
    bridge = ExtensionBridge(page, run.id)
    changed = False
    async def normalize(name):
        nonlocal changed
        if name == 'start' and not changed:
            changed = True
            await page.evaluate("history.replaceState({}, '', location.pathname + '/apply')")
    commands = record_commands(bridge, before=normalize)
    await ApplicationEngine(store).start(run, profile_for('workday'), bridge)
    assert run.status == 'ready_for_review', run.interventions
    assert commands.count('prepare') == 2
    assert not run.submission_attempted


async def test_workday_dates_commit_one_at_a_time_on_leaving_them_and_expose_group_validation(context, store):
    # Like Scoot's live Workday: a date commits from all its parts when focus leaves it, into form state copied at that moment,
    # so two dates left in the same tick keep only the second.
    date = lambda legend: (f'<fieldset><legend>{legend}*</legend><div data-automation-id="dateInputWrapper" onfocusout="commit(\'{legend}\', this)">'
                           '<label>Month<input role="spinbutton"></label><label>Year<input role="spinbutton"></label></div></fieldset>')
    html = (f'<div data-automation-id="myExperiencePage"><div data-intern-group="experience"><div data-intern-row>{date("From")}{date("To")}</div></div></div>'
            '<script>window.form={};function commit(name,e){const base=window.form,v=[...e.querySelectorAll("input")].map(i=>i.value).join("/");'
            'setTimeout(()=>window.form={...base,[name]:v})}</script>')
    page = await open_fixture(context, 'workday', html)
    profile = ApplicantProfile(experience=[Experience(start_date='2026-05', end_date='2026-08')])
    bridge, engine, run, _, config = await prepare(page, store, 'workday', profile)
    await page.wait_for_function('Object.keys(window.form).length == 2', timeout=3000)
    assert await page.evaluate('window.form') == {'From': '5/2026', 'To': '8/2026'}
    await page.locator('fieldset').first.evaluate('e=>e.insertAdjacentHTML("beforeend",`<p data-automation-id="inputAlert">The field From is required and must have a value.</p>`)')
    fields = (await bridge.command('scan')).fields
    assert [f.invalid for f in fields] == [True, True, False, False]
    assert (await bridge.command('snapshot')).errors
    assert not engine.verify(run, profile, fields, config)


async def test_workday_textarea_answer_commits_on_blur(context, store):
    # Workday's textareas save their typed value to React state only when they lose focus.
    html = '''<div data-automation-id="primaryQuestionnairePage">
    <label for=q>Career Aspirations*</label><textarea id=q required onblur="window.saved=this.value"></textarea></div>'''
    page = await open_fixture(context, 'workday', html)
    run = ApplicationRun(job_url=page.url, auto_advance=False)
    store.save_answer(ApprovedAnswer(question='Career Aspirations', value='Facility management', scope_key=run.id))
    await prepare(page, store, 'workday', ApplicantProfile(), run)
    assert await page.evaluate('window.saved') == 'Facility management'


# A saved file with the profile file's own name is the bot's upload from an earlier session (ASML's Workday keeps it in the
# draft), with no proof left of its bytes: it is sent again.
@pytest.mark.parametrize('replace,stop,saved', [(False,False,'old.pdf'),(True,False,'old.pdf'),(True,True,'old.pdf'),(False,False,'new.pdf')])
async def test_workday_saved_resume_is_replaced_only_by_an_explicit_file_answer(context, store, tmp_path, replace, stop, saved):
    import hashlib
    resume = tmp_path / 'new.pdf'
    resume.write_bytes(b'new fixture resume')
    html = f'''<div data-automation-id=myExperiencePage><div aria-labelledby="Resume/CV-section" role=group>
    <input type=file onchange="this.insertAdjacentHTML('afterend',`<div data-automation-id='file-upload-item'><span data-automation-id='file-upload-item-name'>new.pdf</span><span data-automation-id='file-upload-successful'>Successfully Uploaded!</span></div>`);this.files=new DataTransfer().files">
    <div data-automation-id=file-upload-item><span data-automation-id=file-upload-item-name>{saved}</span><span data-automation-id=file-upload-successful>Successfully Uploaded!</span>
    <button type=button data-automation-id=delete-file onclick="window.deletes=(window.deletes||0)+1;setTimeout(()=>this.parentElement.remove(),100)">Delete {saved}</button></div>
    </div></div>'''
    page = await open_fixture(context, 'workday', html)
    replace = replace or saved == 'new.pdf'
    if replace and saved == 'old.pdf':
        store.save_answer(ApprovedAnswer(question='Resume', value=str(resume), scope='global'))
    bridge, _, _, _, _ = await prepare(page, store, 'workday', ApplicantProfile(resume_path=str(resume)))
    await bridge.command('start')
    if stop:
        await page.wait_for_function('window.deletes===1')
        await bridge.stop()
    await page.wait_for_timeout(350)
    [field] = (await bridge.command('scan')).fields
    assert await page.evaluate('window.deletes||0') == int(replace)
    if stop:
        assert field.value == '' and field.file_digest == ''
        return
    assert field.value == ('new.pdf' if replace else 'old.pdf')
    assert field.file_digest == (hashlib.sha256(resume.read_bytes()).hexdigest() if replace else '')


async def test_workday_resume_still_rendering_after_replacement_is_not_a_conflict(context, store, tmp_path):
    # Workday shows a new upload's receipt (loading, no delete button) after the scan; a re-authorize must not take it for the old file.
    resume = tmp_path / 'new.pdf'
    resume.write_bytes(b'new fixture resume')
    html = '''<div data-automation-id=myExperiencePage><div aria-labelledby="Resume/CV-section" role=group>
    <input type=file onchange="this.files=new DataTransfer().files;setTimeout(()=>this.insertAdjacentHTML('afterend',`<div data-automation-id='file-upload-item' id=fresh><span data-automation-id='file-upload-item-name'>new.pdf</span> loading</div>`),300)">
    <div data-automation-id=file-upload-item><span data-automation-id=file-upload-item-name>old.pdf</span><span data-automation-id=file-upload-successful>Successfully Uploaded!</span>
    <button type=button data-automation-id=delete-file onclick="window.deletes=(window.deletes||0)+1;this.parentElement.remove()">Delete old.pdf</button></div>
    </div></div>'''
    page = await open_fixture(context, 'workday', html)
    store.save_answer(ApprovedAnswer(question='Resume', value=str(resume), scope='global'))
    profile = ApplicantProfile(resume_path=str(resume))
    bridge, engine, run, _, _ = await prepare(page, store, 'workday', profile)
    fields = (await bridge.command('scan')).fields
    await page.wait_for_selector('#fresh')
    await engine.authorize(run, profile, fields)
    await page.wait_for_timeout(200)
    assert not [p for p in (await bridge.command('snapshot')).problems if p.kind == 'conflict']
    assert await page.evaluate('window.deletes') == 1


async def test_workday_reordered_saved_jobs_keep_their_own_profile_policies(context, store):
    html = '''<div data-automation-id=myExperiencePage><div data-intern-group=experience>
    <div data-intern-row><label>Company<input value="Second Co"></label><label>Job Title<input value="Tutor"></label><label>I currently work here<input type=checkbox checked></label></div>
    <div data-intern-row><label>Company<input value="First Co"></label><label>Job Title<input value="Intern"></label><label>I currently work here<input type=checkbox></label></div>
    </div></div>'''
    profile = ApplicantProfile(experience=[Experience(employer='First Co', job_title='Intern', current=False), Experience(employer='Second Co', job_title='Tutor', current=True)])
    page = await open_fixture(context, 'workday', html)
    bridge, _, _, _, _ = await prepare(page, store, 'workday', profile)
    fields = (await bridge.command('scan')).fields
    assert [(f.row,f.value) for f in fields if f.label=='Company'] == [(1,'Second Co'),(0,'First Co')]
    assert await page.locator('input[type=checkbox]').evaluate_all('es=>es.map(e=>e.checked)') == [True,False]
    # An unrecognized populated row must not receive another job's checkbox or dates.
    await page.locator('input').first.fill('Unknown Co')
    fields = (await bridge.command('scan')).fields
    assert all(f.row >= 2 for f in fields[:3])


WORKDAY_REJECTED_DATE = '''<div data-automation-id="myExperiencePage"><div data-intern-group="experience"><div data-intern-row>
<fieldset><legend>From*</legend><div data-automation-id="dateInputWrapper">
<label>Month<input role="spinbutton" onkeydown="if(event.isTrusted&&/\\d/.test(event.key))this.dataset.typed=1" onblur="check()"></label>
<label>Year<input role="spinbutton" onkeydown="if(event.isTrusted&&/\\d/.test(event.key))this.dataset.typed=1" onblur="check()"></label>
</div><p data-automation-id="inputAlert" hidden>Enter a valid date.</p></fieldset></div></div></div>
<script>
// Like Workday seen live: a filled value shows, but the form accepts the date only once a person types it.
function check(){document.querySelector('[data-automation-id=inputAlert]').hidden=[...document.querySelectorAll('input')].every(i=>i.dataset.typed);}
</script>'''


async def test_a_date_the_form_rejected_as_filled_is_typed_again_key_by_key(context, store):
    page = await open_fixture(context, 'workday', WORKDAY_REJECTED_DATE)
    profile = ApplicantProfile(experience=[Experience(start_date='2026-06')])
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), profile)
    assert all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert await page.locator('input').evaluate_all('l=>l.map(i=>i.value)') == ['06', '2026']
    assert sum(e['kind'] == 'retyped' for e in store.events(run.id)) == 2


WORKDAY_SOURCE = '''<div data-automation-id="applyFlowMyInfoPage"><h2>My Information</h2>
<div data-automation-id="formField-source"><label for="source">How Did You Hear About Us?*</label>
<div data-automation-id="multiselectInputContainer"><ul role="listbox"></ul>
<input id="source" aria-required="true" data-uxi-widget-type="selectinput" data-uxi-multiselect-id="source-prompt" onclick="show(firstLevel)" onkeydown="if(event.key==='Escape')closeResults()"></div></div></div>
<script>
// Clicking opens the top level; a category (no radio) replaces the list with its own choices.
const firstLevel=[['Job Board'],['UOB Careers Website',1]], boards=[['LinkedIn',1],['JobStreet',1]];
const closeResults=()=>document.querySelector('[data-associated-widget]')?.remove();
function show(list){
    closeResults();
    const popup=document.createElement('div');popup.dataset.associatedWidget='source-prompt';
    popup.innerHTML=list.map(([name,leaf])=>leaf?`<div role="option"><input type="radio"><div data-automation-id="promptOption">${name}</div></div>`
        :`<div role="option" onclick="show(boards)"><div data-automation-id="promptOption">${name}</div></div>`).join('');
    document.body.append(popup);
}
</script>'''


async def test_an_unanswered_workday_prompt_lists_its_choices_one_category_deep(context, store):
    page = await open_fixture(context, 'workday', WORKDAY_SOURCE)
    bridge, *_ = await prepare(page, store, 'workday', ApplicantProfile())
    field = next(f for f in (await bridge.command('scan')).fields if f.label == 'How Did You Hear About Us?')
    options = (await bridge.command('options', {'selector': field.selector, 'query': ''})).options
    assert options == ['UOB Careers Website', 'LinkedIn', 'JobStreet']
    assert not await page.locator('[data-associated-widget]').count()  # Closed again without choosing.


async def test_workday_website_rows_take_the_profiles_links_in_order(context, store):
    rows = ''.join(f'<div role="group" aria-labelledby="Websites-{n}-panel"><label>URL*<input data-automation-id="website" required></label></div>' for n in (1, 2, 3))
    page = await open_fixture(context, 'workday', f'<div data-automation-id="myExperiencePage"><div aria-labelledby="Websites-section">{rows}</div></div>')
    profile = ApplicantProfile(linkedin_url='https://linkedin.com/in/ada', github_url='https://github.com/ada', portfolio_url='https://ada.dev')
    bridge, engine, run, _, config = await prepare(page, store, 'workday', profile)
    assert config['profile']['websiteData']['websites'] == []  # The portfolio is listed once, so no duplicate row is added.
    fields = (await bridge.command('scan')).fields
    assert [(f.group, f.row, f.value) for f in fields] == [('websites', 0, 'https://linkedin.com/in/ada'), ('websites', 1, 'https://github.com/ada'), ('websites', 2, 'https://ada.dev')]
    assert engine.verify(run, profile, fields, config)


async def test_a_long_answer_lists_the_prompt_choices_its_first_words_find(context, store):
    page = await open_fixture(context, 'workday', WORKDAY_PROMPT)
    bridge, *_ = await prepare(page, store, 'workday', ApplicantProfile())
    field = next(f for f in (await bridge.command('scan')).fields if f.label == 'Field of Study')
    # Seen live on Keppel: searching the whole answer found nothing, so there was nothing to match it to.
    found = await bridge.command('options', {'selector': field.selector, 'query': 'Computer Science and Business; Second Major'})
    assert found.options == ['Computer Science']
    assert not await page.locator('[data-associated-widget]').count()


async def test_a_workday_search_that_lists_the_top_of_the_prompt_found_nothing(context, store):
    # Seen live on ASML: a search matching nothing listed the first page of its fields of study ("Accounting", "Aeronautics"…).
    html = WORKDAY_PROMPT.replace("fields=['Accounting','Computer Engineering','Computer Science']",
                                  "fields=['Accounting','Aeronautics','Agribusiness','Architecture','Biology','Chemistry','Computer Science']").replace(
        "const found=list=>list.filter(f=>f.toLowerCase().includes(query.toLowerCase()));",
        "const found=list=>{const hits=list.filter(f=>f.toLowerCase().includes(query.toLowerCase()));return hits.length||list!==fields?hits:list.slice(0,6);};")
    page = await open_fixture(context, 'workday', html)
    bridge, *_ = await prepare(page, store, 'workday', ApplicantProfile())
    field = next(f for f in (await bridge.command('scan')).fields if f.label == 'Field of Study')
    assert (await bridge.command('options', {'selector': field.selector, 'query': 'Data Science & Analytics'})).options == []
    assert (await bridge.command('options', {'selector': field.selector, 'query': 'Science'})).options == ['Computer Science']


def test_a_workday_section_missing_a_profile_row_is_not_verified(store):
    run = ApplicationRun(job_url='https://example.wd1.myworkdayjobs.com/job')
    profile = ApplicantProfile(education=[Education(school='First University'), Education(school='Second University')])
    school = FormField('s', 'School or University', '', 'text', value='First University', group='education', row=0)
    assert ApplicationEngine(store).verify(run, profile, [school], {'files': {}, 'adapter': 'greenhouse'})
    assert not ApplicationEngine(store).verify(run, profile, [school], {'files': {}, 'adapter': 'workday'})
    assert run.interventions[-1].message.startswith('The form shows 1 of your 2 education entries')


WORKDAY_PROMPTS = '''<div data-automation-id="myExperiencePage"><h2>Application Questions</h2>
<div data-automation-id="formField-a"><label>Field of Study<div data-automation-id="multiselectInputContainer"><input data-uxi-widget-type="selectinput" data-uxi-multiselect-id="m1"></div></label></div>
<div data-automation-id="formField-b"><label>Minor<div data-automation-id="multiselectInputContainer"><input data-uxi-widget-type="selectinput" data-uxi-multiselect-id="m2"></div></label></div>
''' + WORKDAY_YEAR.split('<h2>Application Questions</h2>', 1)[1]


async def test_prompts_without_a_matching_option_do_not_starve_the_dropdowns_after_them(context, store, monkeypatch):
    # Seen on Keppel: each search that finds nothing costs ~3 s, and the dropdowns below were never tried.
    monkeypatch.setattr(ApplicationEngine, 'SECTION_POLLS', 100)
    for question, value in (('Field of Study', 'Basket Weaving'), ('Minor', 'Pottery'), ('Year of Study', 'Year 2')):
        store.save_answer(ApprovedAnswer(question=question, value=value, scope='global'))
    page = await open_fixture(context, 'workday', WORKDAY_PROMPTS)
    await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), ApplicantProfile())
    assert await page.get_by_role('button', name='Year of Study').inner_text() == 'Year 2'
