"""Plain test helpers shared by several test modules; fixtures live in conftest.py."""
import asyncio
import json
import time
from pathlib import Path

from core.automation.engine import ApplicationEngine
from core.automation.extension_bridge import ExtensionBridge
from core.automation.review import review_values
from core.automation.models import ApplicantProfile, ApplicationRun, Experience, AccountContext, account_context
from core.automation.speedy_profile import translate

FIXTURES = Path(__file__).parent / 'fixtures' / 'speedyapply'
URLS = json.loads((FIXTURES / 'urls.json').read_text())
EXTENSION = Path(__file__).parents[1] / 'extension'


class MemoryKeychain:
    """Stands in for the OS keychain backend."""
    def __init__(self):
        self.values = {}

    def set_password(self, service, key, value):
        self.values[(service, key)] = value

    def get_password(self, service, key):
        return self.values.get((service, key))


class MemoryLogins:
    """Stands in for 1Password: same create-only, generate-when-no-password behaviour, kept in memory."""
    def __init__(self):
        self.items = {}

    def check(self):
        pass

    def credential(self, site):
        account = site if isinstance(site, AccountContext) else account_context(site)
        return dict(self.items.get(account.key, {})) if account else {}

    def save_credential(self, site, username, password=None, state='verified', *, password_recipe='24,letters,digits,symbols'):
        account = site if isinstance(site, AccountContext) else account_context(site)
        if account.key in self.items:
            raise ValueError('A login for this employer is already in 1Password; edit it there.')
        generated = 'Aa1!' + 'x' * (int(password_recipe.split(',')[0]) - 4)
        self.items[account.key] = {'username': username, 'password': password or generated, 'state': state}

    def one_time_code(self, site):
        account = site if isinstance(site, AccountContext) else account_context(site)
        return self.items.get(account.key, {}).get('totp', '')

    def regenerate_password(self, site, password_recipe):
        account = site if isinstance(site, AccountContext) else account_context(site)
        self.items[account.key]['password'] = 'Bb2!' + 'y' * (int(password_recipe.split(',')[0]) - 4)

    def set_account_state(self, site, state):
        account = site if isinstance(site, AccountContext) else account_context(site)
        if account.key not in self.items:
            raise ValueError('No saved login for this employer.')
        self.items[account.key]['state'] = state


async def until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, 'Condition was not met in time'
        await asyncio.sleep(.05)


def profile_for(site):
    return ApplicantProfile(first_name='Ada', last_name='Example', email='ada@example.test', phone='5551234567',
        address_line1='123 Fictional St', city='Example City', postal_code='12345',
        experience=[Experience(job_title='Engineer', employer='Fictional Co', description='Built examples', start_date='2025-01')] if site == 'seek' else [])


def greenhouse(button=True, extra='', handler="window.submissions=(window.submissions||0)+1;document.body.innerHTML='<h1>Application submitted</h1>'"):
    """The Greenhouse fixture with optional extra fields and a submit button that counts clicks."""
    body = (FIXTURES / 'greenhouse.html').read_text()
    submit = f'<button type="button" id="submit_app" onclick="{handler}">Submit Application</button>' if button else ''
    return body.replace('</form>', extra + submit + '</form>')


def resume_upload(accept=None):
    """A Greenhouse resume control that shows an upload receipt like the real one."""
    accept = f' accept="{accept}"' if accept else ''
    return f'''<div id="s3_upload_for_resume"><label>Resume<input type=file{accept} onchange="this.closest('#s3_upload_for_resume').querySelector('[role=status]').textContent=this.files[0].name+' uploaded'"></label><span role=status></span></div>'''


def account_pages(start, after):
    """A Workday sign-in/create-account flow that shows `start` first and `after` once Create Account is clicked."""
    email = '<label>Email Address<input type=text data-automation-id=email></label><label>Password<input type=password data-automation-id=password></label>'
    create = email + '<label>Verify New Password<input type=password data-automation-id=verifyPassword></label><label><input type=checkbox data-automation-id=createAccountCheckbox>I agree to the terms</label><button type=button data-automation-id=signInLink onclick="show(`signin`)">Sign In</button><button type=button data-automation-id=createAccountSubmitButton onclick="created()">Create Account</button>'
    pages = {
        'signin': email + '<button type=button data-automation-id=createAccountLink onclick="show(`create`)">Create Account</button><button type=button data-automation-id=signInSubmitButton onclick="window.logins=(window.logins||0)+1">Sign In</button>',
        'create': create,
        'error': create + '<div data-automation-id=inputError>An account with this email already exists.</div>',
        'form': '<button>Sign Out</button><label>Preferred Name<input></label>',
        'verification': '<h1>Check your email for the verification email</h1><button onclick=\"show(`signin`)\">Sign In</button>',
    }
    return f'''<div id=root></div><script>
const pages={json.dumps(pages)};
function show(name){{document.getElementById('root').innerHTML=pages[name];}}
function created(){{window.creates=(window.creates||0)+1;const q=s=>document.querySelector(`[data-automation-id=${{s}}]`);
window.created=[q('email').value,q('password').value,q('verifyPassword').value,q('createAccountCheckbox').checked];show('{after}');}}
show('{start}');</script>'''


async def open_fixture(context, site, html=None, url=None):
    """Open the site's URL with every request answered locally by its fixture (or `html`)."""
    page = await context.new_page()
    body = html if html is not None else (FIXTURES / f'{site}.html').read_text()
    await page.route('**/*', lambda route: route.fulfill(body=body, content_type='text/html'))
    await page.goto(url or URLS[site])
    return page


async def prepare(page, store, site, profile=None, run=None):
    """Discover and authorize the site's adapter without starting it."""
    profile = profile or profile_for(site)
    run = run or ApplicationRun(job_url=page.url, auto_advance=False)
    bridge = ExtensionBridge(page, run.id)
    engine = ApplicationEngine(store)
    engine.bridge = bridge
    found = await bridge.discover()
    assert len(found.matches) == 1, found
    assert found.matches[0].adapter.id == site
    config = translate(profile, run, store.answers())
    config['adapter'] = site
    # These fixtures represent sites which already display a resume receipt.
    config['profile']['resumeData'] = {'fileName': 'fixture.pdf'}
    result = await bridge.command('prepare', config, binding=found.matches[0])
    await engine.authorize(run, profile, result.fields)
    return bridge, engine, run, profile, config


COUNT_SUBMISSION = 'window.submissions=(window.submissions||0)+1'


DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'


async def apply(store, page, run, profile=None):
    return await ApplicationEngine(store).start(run, profile or profile_for('greenhouse'), ExtensionBridge(page, run.id))


async def apply_and_send(store, page, run, profile=None, bridge=None):
    """Prepare to review, approve exactly what was reviewed (as Approve & send does), then resume to send it."""
    run = await ApplicationEngine(store).start(run, profile or profile_for('greenhouse'), bridge or ExtensionBridge(page, run.id))
    if run.status == 'ready_for_review' and not run.interventions:
        run.approved_review = review_values(run)
        run = await ApplicationEngine(store).start(run, profile or profile_for('greenhouse'), bridge or ExtensionBridge(page, run.id))
    return run


def record_commands(bridge, before=None, after=None):
    """Log every extension command; `await before(name)` runs ahead of each one and `after(name)` once it returns."""
    sent, command = [], bridge.command
    async def recorded(name, payload=None, binding=None):
        sent.append(name)
        if before:
            await before(name)
        result = await command(name, payload, binding)
        if after:
            after(name)
        return result
    bridge.command = recorded
    return sent


URL = 'https://a.wd1.myworkdayjobs.com/job/R123'


def capture_starts(view, monkeypatch):
    """Replace the browser service with a recorder of (run, profile, credential) starts."""
    started = []
    monkeypatch.setattr(view.service, 'start', lambda run, profile, credential, **kwargs: started.append((run, profile, dict(credential) if credential else credential)) or True)
    return started
