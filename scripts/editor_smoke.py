"""Optional Chrome smoke test. Run against a local --fake server on port 9187."""

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome")
    t = b.new_page(viewport={"width": 1300, "height": 900}, device_scale_factor=0.65)
    t.on("pageerror", lambda e: print(e))
    t.set_default_timeout(10000)
    t.goto("http://127.0.0.1:9187")
    t.click("#btnNewSession")
    t.fill("#promptInput", "校园生活，6页")
    t.click("#sendBtn")
    t.locator("[data-edit]").last.click()
    d = t.locator(".deck-editor")
    d.locator("[data-add]").click()
    d.locator("[data-title]").fill("社团招新")
    d.locator("[data-items]").fill("街舞社\n摄影社")
    d.locator("[data-down]").click()
    d.locator("[data-delete]").click()
    d.locator("[data-undo]").click()
    assert d.locator("[data-title]").input_value() == "社团招新"
    d.locator('[data-index="2"]').drag_to(d.locator('[data-index="3"]'))
    assert "社团招新" in d.locator('[data-index="3"]').inner_text()
    d.locator("[data-rewrite]").click()
    d.locator(".rewrite-panel textarea").fill("突出招新亮点")
    d.locator("[data-generate]").click()
    d.locator("[data-apply]:enabled").wait_for()
    t.keyboard.press("Escape")
    assert d.is_visible() and d.locator("[data-title]").input_value() == "社团招新"
    d.locator("[data-rewrite]").click()
    d.locator(".rewrite-panel textarea").fill("突出招新亮点")
    d.locator("[data-generate]").click()
    d.locator("[data-apply]").click()
    assert "突出招新亮点" in d.locator("[data-title]").input_value()
    d.locator("[data-undo]").click()
    assert d.locator("[data-title]").input_value() == "社团招新"
    with t.expect_response("**/api/tasks") as res:
        d.locator("[data-save]").click()
    assert res.value.status == 202
    t.locator(".task-result.is-success").nth(1).wait_for()
    t.reload()
    t.locator("[data-edit]").last.click()
    d.locator('[data-index="3"]').click()
    assert d.locator("[data-title]").input_value() == "社团招新"
    assert d.locator("[data-items]").input_value() == "街舞社\n摄影社"
    b.close()
