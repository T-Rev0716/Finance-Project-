"""Workspace browser acceptance: links, drafts, follow-up dates, comparisons, import errors, review settings, theme.

Called by verify_review_workflow.py last among the workflow checks, signed in.
"""
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

from playwright.sync_api import expect

from harness_api import APP_ORIGIN, SameSiteApi

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from app import service  # noqa: E402
from app.review_settings import ReviewSettings  # noqa: E402

WIDTHS = {'desktop': 1360, 'mobile': 390}
OLD_LIMIT = re.compile(r'(?<![\d.,$])(?:20|35|10|60)(?:\.0+)?\s?%')


PREPARE = {'brief': 'Prepare brief', 'report': 'Prepare client report'}


def verify_review_settings(page, db_path):
    """Every page shows the limits saved with its analysis. This one was made with four other limits."""
    file = BACKEND / 'tests' / 'data' / 'between_settings.csv'
    aid = service.analyze_csv(file.read_bytes(), 'other-settings.csv', db_path, ReviewSettings(15, 30, 5, 50))['analysis_id']
    expected = {
        'review': ['limit 15%', 'limit 30%', 'limit 5%', 'limit 50%', 'above the 15.0% review threshold'],
        'portfolio': ['30% review setting for one sector'],
        'compare': ['Cash, 5% review setting: above it today', '50% review setting: above it today'],
        'brief': ['one company above 15.0%, one sector above 30.0%, cash above 5.0%, and stocks above 50.0%'],
        'report': ['The client reads: Cash is 7.0% of the portfolio.'],
    }
    for tab, texts in expected.items():
        page.goto(f'{APP_ORIGIN}/workspace?analysis={aid}&tab={tab}')
        main = page.get_by_role('main')
        if tab in PREPARE:
            main.get_by_role('button', name=PREPARE[tab]).click()
        for text in texts:
            expect(main).to_contain_text(text)
        spoken = main.locator('[aria-label]').evaluate_all("nodes => nodes.map(n => n.getAttribute('aria-label')).join(' ')")
        assert not (old := OLD_LIMIT.findall(f'{main.inner_text()} {spoken}')), f'{tab} still shows {old}'


def verify_brief_on_a_phone(page):
    """File names, fingerprints and tables are wider than a phone. The table may scroll, the page may not."""
    api = SameSiteApi(page)
    aid = next(a['id'] for a in api.get('/analyses').json()['analyses'] if a['source_name'].startswith('margaret'))
    assert api.post(f'/analyses/{aid}/brief').status == 200
    exported = page.context.new_page()
    for view, show in [
            (page, lambda: page.goto(f'{APP_ORIGIN}/workspace?analysis={aid}&tab=brief')),
            (exported, lambda: exported.set_content(api.get(f'/analyses/{aid}/brief/html').text()))]:
        view.set_viewport_size({'width': WIDTHS['mobile'], 'height': 850})
        show()
        expect(view.get_by_role('heading', name='Data Assumptions')).to_be_visible()
        extra = view.evaluate('document.documentElement.scrollWidth - window.innerWidth')
        assert extra <= 0, f'The brief overflows by {extra}px: {view.url}'
    exported.close()


def verify_workspace(page, out, db_path):
    api = SameSiteApi(page)
    page.set_viewport_size({'width': 1360, 'height': 900})
    page.goto(f'{APP_ORIGIN}/workspace')
    overview = page.get_by_role('region', name='Start a review')

    # A rejected file lists each problem separately and leaves the page usable.
    header = 'ticker,security_name,asset_class,sector,shares,market_value,cost_basis,account_type,risk_tolerance,client_goal'
    bad = f'{header}\nVTI,Fund,Equity,Mixed,1,abc,1,Taxable,Moderate,Growth\nBND,Fund,Fixed Income,Bond,1,5,1,Piggy bank,Moderate,Growth\n'
    file_input = page.get_by_label('Portfolio CSV file')
    file_input.set_input_files({'name': 'broken.csv', 'mimeType': 'text/csv', 'buffer': bad.encode()})
    problems = overview.get_by_role('alert')
    expect(problems).to_contain_text('broken.csv was not analyzed')
    expect(problems.get_by_role('listitem')).to_have_count(2)
    file_input.set_input_files({'name': 'notes.xlsx', 'mimeType': 'application/octet-stream', 'buffer': b'x'})
    expect(problems).to_contain_text('Choose a .csv file')

    # Cash and equity at 5% / 95%: a clean upload path, then a finding with a follow-up date.
    good = f'{header}\nAAA,Alpha,Equity,Tech,1,95000,90000,Taxable,Moderate,Growth\nCCC,Cash fund,Cash,Cash,1,5000,5000,Taxable,Moderate,Growth\n'
    file_input.set_input_files({'name': 'fictional.csv', 'mimeType': 'text/csv', 'buffer': good.encode()})
    expect(page.get_by_role('heading', name='fictional.csv')).to_be_visible()
    aid = api.get('/analyses').json()['analyses'][0]['id']
    expect(page).to_have_url(f'{APP_ORIGIN}/workspace?analysis={aid}')
    checks = page.get_by_role('region', name='Review checks')
    expect(checks.get_by_text('Within threshold')).to_have_count(1)
    expect(checks.get_by_text('Does not apply')).to_have_count(1)

    card = page.get_by_role('article').first
    card.get_by_label('Review status').select_option('follow_up')
    yesterday = (date.today() - timedelta(days=2)).isoformat()
    card.get_by_label('Follow up by').fill(yesterday)
    card.get_by_label('Advisor note', exact=True).fill('Dated follow-up from the browser check.')
    card.get_by_label('Advisor note', exact=True).press('Control+Enter')
    expect(card.get_by_role('status')).to_have_text('Review saved.')
    expect(card.get_by_text('Overdue', exact=False)).to_be_visible()

    # Drafts survive browsing; opening a different analysis asks before discarding them.
    card.get_by_label('Advisor note', exact=True).fill('Unsaved draft.')
    page.get_by_role('tab', name='Portfolio').click()
    page.get_by_role('link', name='Overview', exact=True).click()
    work = page.get_by_role('region', name='Follow-ups')
    expect(work.get_by_role('button').first).to_contain_text('Dated follow-up from the browser check.')
    expect(work.get_by_text('overdue', exact=True).or_(work.get_by_text('1 overdue'))).to_be_visible()
    page.screenshot(path=str(out / 'workspace-overview.png'), full_page=True)
    messages = []
    page.once('dialog', lambda d: (messages.append(d.message), d.dismiss()))
    page.get_by_role('region', name='Recent analyses').get_by_role('button', name='Margaret, retired at 62').first.click()
    assert messages and 'review notes' in messages[0], messages
    expect(page).to_have_url(f'{APP_ORIGIN}/workspace')
    work.get_by_role('button').first.click()
    expect(card.get_by_label('Advisor note', exact=True)).to_have_value('Unsaved draft.')
    card.get_by_label('Advisor note', exact=True).fill('Dated follow-up from the browser check.')

    # Tabs: arrow keys, address, Back and refresh.
    page.get_by_role('tab', name='Review').focus()
    page.keyboard.press('ArrowRight')
    expect(page.get_by_role('tab', name='Portfolio')).to_be_focused()
    expect(page).to_have_url(f'{APP_ORIGIN}/workspace?analysis={aid}&tab=portfolio')
    page.go_back()
    expect(page.get_by_role('tab', name='Review')).to_have_attribute('aria-selected', 'true')
    page.go_forward()
    page.reload()
    expect(page.get_by_role('tab', name='Portfolio')).to_have_attribute('aria-selected', 'true')
    holdings = page.get_by_role('region', name='Holdings')
    holdings.get_by_label('Search holdings').fill('alpha')
    expect(holdings.get_by_role('row')).to_have_count(3)  # header, match, total

    # Comparison: incomplete totals cannot be saved; the saved figures come from the server.
    page.get_by_role('tab', name='Compare').click()
    targets = page.get_by_role('region', name='Target allocation')
    result = page.get_by_role('region', name='Comparison result')
    targets.get_by_label('Equity').fill('60')
    expect(targets.get_by_role('status')).to_contain_text('35% left to assign')
    result.get_by_label('Name').fill('Browser comparison')
    expect(result.get_by_role('button', name='Save comparison')).to_be_disabled()
    targets.get_by_label('Cash').fill('15')
    targets.get_by_label('Add an asset class').fill('fixed income')
    targets.get_by_role('button', name='Add', exact=True).click()
    targets.get_by_role('textbox', name='Fixed Income').fill('25')
    expect(result.get_by_text('$35,000', exact=True).first).to_be_visible()
    expect(result.get_by_text('above it at the target', exact=False)).to_be_visible()
    page.screenshot(path=str(out / 'workspace-compare.png'), full_page=True)
    result.get_by_role('button', name='Save comparison').click()
    expect(result.get_by_role('status')).to_contain_text('Saved')
    saved = api.get(f'/analyses/{aid}/comparisons').json()['comparisons']
    assert [(r['asset_class'], r['difference_value']) for r in saved[0]['result']['rows']] == [
        ('Equity', '-35000.00'), ('Cash', '10000.00'), ('Fixed Income', '25000.00')], saved
    page.reload()
    expect(page.get_by_role('region', name='Saved comparisons')).to_contain_text('Browser comparison')

    verify_review_settings(page, db_path)
    verify_brief_on_a_phone(page)
    page.set_viewport_size({'width': 1360, 'height': 900})

    # An unknown analysis explains itself instead of loading forever.
    page.goto(f'{APP_ORIGIN}/workspace?analysis=999999')
    expect(page.get_by_role('alert').filter(has_text='was not found')).to_be_visible()
    page.get_by_role('button', name='Go to overview').click()

    # A link opened while signed out returns to the same place after sign-in is requested.
    signed_out = page.context.browser.new_context()
    visitor = signed_out.new_page()
    visitor.goto(f'{APP_ORIGIN}/workspace?analysis={aid}&tab=compare&next=https://example.com')
    expect(visitor).to_have_url(f'{APP_ORIGIN}/login?next=%2Fworkspace%3Fanalysis%3D{aid}%26tab%3Dcompare')
    signed_out.close()

    # Theme choice persists; no page scrolls sideways in either theme at either width.
    page.get_by_role('button', name='Switch to dark theme').click()
    page.reload()
    assert page.evaluate('document.documentElement.dataset.theme') == 'dark'
    for theme in ('dark', 'light'):
        page.evaluate(f"localStorage.setItem('advisorlens-theme', '{theme}')")
        for label, width in WIDTHS.items():
            page.set_viewport_size({'width': width, 'height': 850})
            for name, path in [('overview', ''), ('history', '?view=history')] + [
                    (tab, f'?analysis={aid}&tab={tab}') for tab in ('review', 'portfolio', 'compare', 'brief', 'report')]:
                page.goto(f'{APP_ORIGIN}/workspace{path}')
                page.wait_for_load_state('networkidle')
                extra = page.evaluate('document.documentElement.scrollWidth - window.innerWidth')
                assert extra <= 0, f'{name} overflows by {extra}px at {width}px ({theme})'
    page.set_viewport_size({'width': 1360, 'height': 900})
    (out / 'workspace-result.json').write_text(json.dumps({'status': 'passed', 'checks': [
        'import-problems-listed', 'upload', 'rule-check-outcomes', 'follow-up-date-and-worklist',
        'draft-survives-browsing', 'discard-needs-confirmation', 'tab-keyboard-back-refresh', 'holdings-search',
        'comparison-blocked-until-100-percent', 'comparison-saved-from-server-figures',
        'pages-show-the-settings-of-their-analysis', 'brief-fits-a-phone', 'unknown-analysis-message',
        'deep-link-through-sign-in', 'theme-persists', 'no-horizontal-overflow']}))
