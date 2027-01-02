"""Offline custom shortcut regression. Run with python -m tests.test_custom_shortcuts."""
from playwright.sync_api import expect, sync_playwright

from diagnostics.ui_interactions_offline import ORIGIN, fixture_html
from tests.test_player_seek import route_fixture


SHORTCUTS = 'bridge.shortcuts.v1'
V1 = 'bridge.playerKeys.v1'
V2 = 'bridge.playerKeys.v2'
OLD_KEYS = list('abcdpshgzx')
V2_KEYS = list('tbcqpshgzx')


def activate(locator):
    locator.evaluate('button => {button.focus(); button.click()}')


def open_editor(page):
    activate(page.locator('#setopen'))
    activate(page.locator('#set .snav [data-pane=playback]'))
    editor = page.locator('#playerKeys')
    expect(editor).to_be_visible()
    editor.evaluate('details => {details.open = true}')
    return editor


def field(editor, name):
    return editor.get_by_role('button', name=f'{name} ·', exact=False)


def record(page, editor, name, key):
    activate(field(editor, name))
    page.keyboard.press(key)


def seed(page, **values):
    page.evaluate('''values => {
      localStorage.clear();
      for (const [key, value] of Object.entries(values)) localStorage.setItem(key, JSON.stringify(value));
    }''', values)
    page.reload()


def migration(page):
    seed(page, **{V1: OLD_KEYS})
    editor = open_editor(page)
    expect(field(editor, '循环起点')).to_have_text('Q')
    expect(field(editor, '添加书签')).to_have_text('E')
    expect(field(editor, '视频后退 5 秒').first).to_have_text('A')
    seed(page, **{V1: OLD_KEYS, V2: V2_KEYS})
    editor = open_editor(page)
    expect(field(editor, '循环起点')).to_have_text('T')
    expect(field(editor, '添加书签')).to_have_text('Q')
    seed(page, **{V1: OLD_KEYS, V2: OLD_KEYS, SHORTCUTS: {'fullscreen': ['Escape']}})
    editor = open_editor(page)
    expect(field(editor, '循环起点')).to_have_text('Q')
    expect(field(editor, '切换全屏')).to_have_text('F')


def rebind(page):
    seed(page, **{V2: V2_KEYS})
    editor = open_editor(page)
    status = editor.get_by_role('status')
    record(page, editor, '切换全屏', 'm')
    expect(status).to_contain_text('已用于「显示或隐藏控件」')
    expect(field(editor, '切换全屏')).to_have_attribute('data-recording', '')
    page.keyboard.down('Escape')
    page.keyboard.down('Escape')
    page.keyboard.up('Escape')
    expect(status).to_have_text('已取消录制')
    expect(page.locator('#set')).to_have_class('on')

    record(page, editor, '切换全屏', 'Shift+y')
    record(page, editor, '聚焦搜索', 'y')
    record(page, editor, '切换静音', '0')
    record(page, editor, '下一张图', '0')
    expect(status).to_contain_text('已用于「切换静音」')
    page.keyboard.press('Escape')
    record(page, editor, '下一张图', 'e')
    expect(status).to_have_text('已保存「下一张图」')
    record(page, editor, '显示或隐藏控件', 'u')
    record(page, editor, '打开或收起评论', 'v')
    record(page, editor, '添加书签', 'e')
    record(page, editor, '上批', 'Shift+ArrowUp')
    record(page, editor, '切换到下载', '9')
    record(page, editor, '下载当前作品', '9')
    assert page.evaluate('(key) => JSON.parse(localStorage.getItem(key)).fullscreen', SHORTCUTS) == ['Shift+y']

    page.reload()
    editor = open_editor(page)
    expect(field(editor, '切换全屏')).to_have_text('Shift + Y')
    expect(field(editor, '聚焦搜索')).to_have_text('Y')
    expect(field(editor, '循环起点')).to_have_text('T')
    activate(page.locator('#setclose'))
    page.evaluate('render()')
    expect(page.locator('#newer')).to_have_attribute('title', '更新的一批（Shift + ↑）')
    page.keyboard.down('y')
    expect(page.locator('#search')).to_be_focused()
    page.keyboard.down('y')
    page.keyboard.up('y')
    expect(page.locator('#search')).to_have_value('')
    page.keyboard.press('y')
    expect(page.locator('#search')).to_have_value('y')
    page.keyboard.press('Escape')


def player(page):
    page.evaluate('''media => {
      resolverUp = true; _plog = () => {}; ensurePreload = () => {};
      resolveUrl = () => Promise.resolve({ok:true, kind:'video', url:media});
    }''', ORIGIN + 'shortcut-fixture.webm')
    activate(page.locator('#grid .shot-play').first)
    page.wait_for_function('fullscreenPlayerElement === playBox && curVideo()?.readyState >= 2')
    page.keyboard.press('f')
    assert page.evaluate('document.fullscreenElement === playBox')
    page.keyboard.press('Shift+y')
    page.wait_for_function('!document.fullscreenElement && !!playId')
    page.keyboard.down('Shift')
    page.keyboard.down('y')
    page.wait_for_function('fullscreenPlayerElement === playBox')
    page.keyboard.up('Shift')
    page.keyboard.down('y')
    page.keyboard.up('y')
    assert page.evaluate('document.fullscreenElement === playBox && !!playId')
    page.keyboard.press('Shift+y')
    page.wait_for_function('!document.fullscreenElement && !!playId')

    page.evaluate('setPlayerHud(false); focusPlayer()')
    expect(page.locator('#pldownload')).to_have_attribute('title', '下载当前作品（9）')
    page.evaluate('''() => {
      window.requestedDownloads = [];
      libraryDownloads.add = rows => requestedDownloads.push(rows[0].aweme_id);
    }''')
    page.keyboard.press('9')
    assert page.evaluate('requestedDownloads.length === 1 && requestedDownloads[0] === playId')
    page.keyboard.press('m')
    assert page.evaluate('playerHud.hidden')
    page.keyboard.down('u')
    page.keyboard.down('u')
    page.keyboard.up('u')
    assert page.evaluate('!playerHud.hidden')
    page.keyboard.press('u')
    assert page.evaluate('playerHud.hidden')
    page.keyboard.press('v')
    expect(page.locator('#commentsToggle')).to_have_attribute('aria-expanded', 'true')
    page.keyboard.press('v')
    expect(page.locator('#commentsToggle')).to_have_attribute('aria-expanded', 'false')

    page.evaluate('''() => {
      const input = document.createElement('textarea');
      input.id = 'shortcutTestInput';
      screenBox().append(input);
      input.focus();
    }''')
    page.keyboard.press('Shift+Y')
    page.keyboard.press('u')
    expect(page.locator('#shortcutTestInput')).to_have_value('Yu')
    assert page.evaluate('!document.fullscreenElement && playerHud.hidden')
    page.evaluate('document.querySelector("#shortcutTestInput").remove();focusPlayer()')
    page.evaluate('''() => {
      playerViewport.dispatchEvent(new CompositionEvent('compositionstart', {bubbles:true}));
    }''')
    page.keyboard.press('u')
    assert page.evaluate('playerHud.hidden')
    page.evaluate('playerViewport.dispatchEvent(new CompositionEvent("compositionend", {bubbles:true}))')
    page.keyboard.press('e')
    assert page.locator('#playerMarks .mark-jump').count() == 1
    before = page.evaluate('volMuted')
    page.keyboard.press('0')
    assert page.evaluate('volMuted') != before
    expect(page.locator('#plmute')).to_have_attribute('title', '静音（0）' if before else '取消静音（0）')
    page.keyboard.press('Escape')
    page.wait_for_function('!playId && document.activeElement.matches(".card")')
    page.keyboard.press('9')
    expect(page.locator('body')).to_have_attribute('data-tab', 'downloads')


def reset(page):
    editor = open_editor(page)
    activate(editor.get_by_role('button', name='恢复默认键位'))
    expect(field(editor, '切换全屏')).to_have_text('F')
    expect(field(editor, '循环起点')).to_have_text('Q')
    expect(field(editor, '打开或收起评论')).to_have_text('未设置')
    page.reload()
    editor = open_editor(page)
    expect(field(editor, '循环起点')).to_have_text('Q')
    expect(field(editor, '切换静音')).to_have_text('Shift + M')


def main():
    errors = []
    html = fixture_html(4)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True, args=['--no-first-run', '--mute-audio'])
        context = browser.new_context(service_workers='block', viewport={'width': 1280, 'height': 850})
        context.route('**/*', lambda route: route_fixture(route, html))
        page = context.new_page()
        page.set_default_timeout(6000)
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(ORIGIN)
        for check in (migration, rebind, player, reset):
            check(page)
            assert not errors, errors
            print(f'PASS {check.__name__}', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
