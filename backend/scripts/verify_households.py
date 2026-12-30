"""Household browser acceptance, called by the isolated workflow harness."""
import json
import re

from playwright.sync_api import expect

from harness_api import SameSiteApi, start_sample


def verify_households(page, out):
    api=SameSiteApi(page)
    page.set_viewport_size({'width':1440,'height':1000})
    page.goto('http://127.0.0.1:3100/households')
    page.get_by_role('button',name='Use fictional example',exact=True).click()
    page.get_by_label('Household name',exact=True).fill('Browser test household')
    page.get_by_role('button',name='Save household',exact=True).click()
    expect(page.get_by_role('status')).to_have_text('Household saved · version 1.')
    summary=page.get_by_role('region',name='Saved household summary')
    expect(summary.get_by_text('$560,000',exact=True)).to_be_visible()
    expect(summary.get_by_text('$2,600',exact=True)).to_be_visible()
    page.reload()
    page.get_by_role('button',name='Browser test household Version 1',exact=True).click()
    expect(page.get_by_label('Household name',exact=True)).to_have_value('Browser test household')
    expect(page.get_by_label('Goal 2 target amount (USD)',exact=True)).to_have_value('')
    page.get_by_label('Cash flow 4 amount (USD)',exact=True).fill('')
    complete=page.get_by_role('checkbox',name='I have reviewed the income and spending inventory for completeness.')
    expect(complete).not_to_be_checked()
    expect(complete).to_be_disabled()
    page.get_by_role('button',name='Save household',exact=True).click()
    expect(page.get_by_role('status')).to_have_text('Household saved · version 2.')
    expect(summary.get_by_role('paragraph').filter(has_text='Not established')).to_be_visible()
    page.get_by_label('Cash flow 4 amount (USD)',exact=True).fill('12000')
    page.get_by_role('button',name='Add cash flow',exact=True).click()
    page.get_by_label('Cash flow 5 name',exact=True).fill('From joint savings')
    page.get_by_label('Cash flow 5 category',exact=True).select_option('withdrawal')
    page.get_by_label('Cash flow 5 amount (USD)',exact=True).fill('1000')
    complete.check()
    page.get_by_role('button',name='Save household',exact=True).click()
    expect(page.get_by_role('status')).to_have_text('Household saved · version 3.')
    # Money taken from savings is said beside the balance, never added to it.
    expect(summary.get_by_text('$2,600',exact=True)).to_be_visible()
    expect(summary.get_by_text('Withdrawals of $1,000 a month are not included.',exact=True)).to_be_visible()
    page.get_by_role('button',name='Load saved versions',exact=True).click()
    expect(page.locator('summary').filter(has_text='Version 1 ·')).to_be_visible()
    page.evaluate('window.scrollTo(0,0)')
    page.screenshot(path=str(out/'household-desktop.png'),full_page=True)
    page.screenshot(path=str(out/'household-overview.png'))
    page.set_viewport_size({'width':390,'height':844})
    page.screenshot(path=str(out/'household-mobile.png'),full_page=True)
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Household mobile overflow'

    hid=api.get('/households').json()['households'][0]['id']
    saved=api.get(f'/households/{hid}').json()
    saved['profile']['priorities']='Changed in another session.'
    assert api.put(f'/households/{hid}',data={'profile':saved['profile'],'expected_version':3}).status==200
    page.get_by_label('Priorities and values',exact=True).fill('Keep this unsaved draft.')
    page.get_by_role('button',name='Save household',exact=True).click()
    expect(page.get_by_role('main').get_by_role('alert')).to_contain_text('updated elsewhere')
    expect(page.get_by_label('Priorities and values',exact=True)).to_have_value('Keep this unsaved draft.')
    page.once('dialog',lambda dialog:dialog.accept())
    page.get_by_role('button',name='Discard draft and load latest household',exact=True).click()
    expect(page.get_by_label('Priorities and values',exact=True)).to_have_value('Changed in another session.')

    page.set_viewport_size({'width':1440,'height':1000})
    page.get_by_role('link',name='Overview',exact=True).click()
    start_sample(page,'Concentrated growth')
    page.get_by_label('Saved household',exact=True).select_option(str(hid))
    page.get_by_role('button',name='Attach snapshot',exact=True).click()
    confirm=page.get_by_role('group',name='Confirm household attachment')
    expect(confirm).to_contain_text('Browser test household')
    expect(confirm).to_contain_text('growth_concentrated.csv')
    confirm.get_by_role('button',name='Cancel',exact=True).click()
    expect(confirm).to_be_hidden()
    assert api.get(f'/analyses/{api.get("/analyses").json()["analyses"][0]["id"]}/household').json()['context'] is None
    page.get_by_role('button',name='Attach snapshot',exact=True).click()
    confirm.scroll_into_view_if_needed()
    page.screenshot(path=str(out/'household-confirm.png'))
    confirm.get_by_role('button',name='Confirm permanent attachment',exact=True).click()
    expect(page.get_by_text('Browser test household · version 4',exact=True)).to_be_visible()
    saved=api.get(f'/households/{hid}').json()
    saved['profile']['name']='Later household name'
    assert api.put(f'/households/{hid}',data={'profile':saved['profile'],'expected_version':4}).status==200
    page.reload()
    expect(page.get_by_text('Browser test household · version 4',exact=True)).to_be_visible()
    expect(page.get_by_text('Changed in another session.',exact=True)).to_be_visible()
    expect(page.get_by_text(re.compile('^Version 5 of this profile was saved on .* This analysis keeps version 4'))).to_be_visible()
    page.screenshot(path=str(out/'household-attached.png'))
    (out/'household-result.json').write_text(json.dumps({'status':'passed','checks':[
        'create','reload','unknown-versus-zero','irregular-expense-conversion','withdrawal-is-not-income','inventory-confirmation',
        'history','stale-update-conflict','mobile-overflow','attach-requires-confirmation',
        'analysis-snapshot-remains-frozen','newer-version-announced']}))
