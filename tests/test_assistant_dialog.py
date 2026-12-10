"""The AI settings dialog (gui/views/assistant_dialog.py): consent, providers and what cloud providers may receive."""
from core.automation.models import ApplicationRun
from gui.views.assistant_dialog import AssistantDialog


def test_cloud_assistant_requires_consent(window):
    dialog = AssistantDialog(window.store, ApplicationRun(job_url='https://jobs.lever.co/example/1'))
    dialog.start()
    assert dialog.worker is None and 'consent' in dialog.notice.text()


def test_each_ai_provider_keeps_its_own_model_and_key(window):
    settings, vault = window.settings_view, window.store.vault
    settings.provider.setCurrentIndex(settings.provider.findData('openai'))
    assert window.store.get('ai_provider') == 'openai' and settings.ai_model.text() == 'gpt-6-luna'
    settings.ai_key.setText('sk-test')
    settings.save_api_key()
    assert vault.get('openai-api-key') == 'sk-test' and not vault.get('gemini-api-key')
    assert 'OpenAI' in AssistantDialog(window.store, ApplicationRun(job_url='https://jobs.lever.co/example/1')).consent.text()


def test_a_local_server_is_the_default_and_cloud_providers_never_get_values_unless_allowed(window):
    settings, store = window.settings_view, window.store
    settings.categories.setCurrentIndex(1)  # Open AI assistance.
    assert settings.provider.currentData() == 'compatible' and settings.ai_url.text() == 'http://localhost:1234/v1'
    assert not settings.ai_facts.isVisibleTo(settings) and 'On this Mac' in settings.ai_privacy.text()
    settings.ai_url.setText('http://example.com/v1')
    settings.save_url()
    assert store.get('compatible_url') is None  # Plain http is refused off this Mac.
    for provider in ('anthropic', 'deepseek'):
        settings.provider.setCurrentIndex(settings.provider.findData(provider))
        assert not settings.ai_form.isRowVisible(settings.ai_url) and settings.ai_facts.isVisibleTo(settings)
        assert not settings.ai_facts.isChecked() and 'never their values' in settings.ai_privacy.text()
    assert 'China' in settings.ai_privacy.text()
    settings.ai_facts.setChecked(True)
    assert store.get('deepseek_facts') is True and not store.get('anthropic_facts')
    assert settings.ai_model.text() == 'deepseek-flash'
