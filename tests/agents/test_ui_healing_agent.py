import html
import json
import re
import shutil
import subprocess
import sys

import pytest
from agents import UIHealingAgent
from mcp_server import call_tool, list_tools


def test_heal_xpath_to_accessible_button_role():
    """
    An XPath that names the button by its text gives a role locator for that button.
    """
    agent = UIHealingAgent()
    dom_snippet = """
    <div class="search-form-container">
        <form>
            <div class="row"><input type="text" value="ATH" /></div>
            <div class="actions">
                <button type="submit" class="btn btn-primary btn-lg">Search Flights</button>
            </div>
        </form>
    </div>
    """
    result = agent.heal_selector(
        broken_selector="//div[2]/form/div[3]/button[contains(., 'Search')]",
        dom_snippet=dom_snippet,
        failure_message="TimeoutError: locator.click: Timeout 5000ms exceeded waiting for locator('//div[2]/form/div[3]/button[contains(., 'Search')]')",
        target_action="click",
    )

    assert result["healed_selector"] == "page.getByRole('button', { name: 'Search Flights' })"
    assert result["confidence_score"] >= 0.95
    assert result["resilience_rating"] == "HIGH"
    assert "XPath" in result["diagnosis"]
    assert "await page.getByRole('button', { name: 'Search Flights' }).click();" in result["code_replacement"]


def test_heal_broken_class_to_testid():
    """
    Validates healing a broken CSS class name to an explicit data-testid test contract.
    """
    agent = UIHealingAgent()
    dom_snippet = """
    <div class="payment-modal">
        <button class="legacy-btn-v2024 active" data-testid="confirm-booking-btn">
            Confirm &amp; Pay
        </button>
    </div>
    """
    result = agent.heal_selector(
        broken_selector=".legacy-btn-v2024",
        dom_snippet=dom_snippet,
        target_action="click",
    )

    assert result["healed_selector"] == "page.getByTestId('confirm-booking-btn')"
    assert result["confidence_score"] >= 0.98
    assert result["resilience_rating"] == "HIGH"
    assert "CSS" in result["diagnosis"]
    # The page shows "Confirm & Pay", so that is the name Playwright compares.
    assert "page.getByRole('button', { name: 'Confirm & Pay' })" in result["alternatives"]


def test_heal_input_placeholder():
    """
    Validates healing an input locator by targeting placeholder attribute.
    """
    agent = UIHealingAgent()
    dom_snippet = """
    <div class="input-field">
        <input id="origin-dynamic-12345" type="text" placeholder="Origin Airport (e.g. ATH)" />
    </div>
    """
    result = agent.heal_selector(
        broken_selector="#origin-dynamic-12345",
        dom_snippet=dom_snippet,
        target_action="fill('ATH')",
    )

    assert result["healed_selector"] == "page.getByPlaceholder('Origin Airport (e.g. ATH)')"
    assert result["confidence_score"] >= 0.92
    assert result["resilience_rating"] == "HIGH"


@pytest.mark.parametrize(
    "target_action,call",
    [
        ("click", "click()"),
        ("fill('ATH')", "fill('ATH')"),
        ("press('Enter')", "press('Enter')"),
        ("click()", "click()"),
    ],
)
def test_suggested_code_calls_the_action_once(target_action, call):
    """An action that already has its arguments gets no second pair of brackets."""
    result = UIHealingAgent().heal_selector(
        broken_selector="#origin",
        dom_snippet='<input id="origin" type="text" placeholder="Origin" />',
        target_action=target_action,
    )
    assert result["status"] == "VERIFIED"
    assert result["code_replacement"] == f"await {result['healed_selector']}.{call};"


@pytest.mark.anyio
async def test_ui_healing_agent_async_execution():
    """
    Validates end-to-end async execution of UIHealingAgent with event generation.
    """
    agent = UIHealingAgent()
    dom_snippet = '<button data-testid="login-submit">Sign In</button>'
    run = await agent.execute(
        task="Heal broken login button locator",
        context={
            "broken_selector": "//button[@class='btn-signin']",
            "dom_snippet": dom_snippet,
            "target_action": "click",
        },
    )

    assert run.status == "COMPLETED"
    assert any(e.event_type == "SELECTOR_HEALED" for e in run.events)
    output_data = json.loads(run.output)
    assert output_data["healed_selector"] == "page.getByTestId('login-submit')"


def test_heal_playwright_selector_mcp_tool():
    """
    Validates MCP tool registry and invocation for heal_playwright_selector.
    """
    tools = list_tools()
    assert any(t["name"] == "heal_playwright_selector" for t in tools)

    resp = call_tool(
        "heal_playwright_selector",
        {
            "broken_selector": "//div[1]/form/button",
            "dom_snippet": '<button data-testid="submit-pax">Proceed to Payment</button>',
            "failure_message": "waiting for getByRole('button', { name: 'Proceed to Payment' })",
            "target_action": "click",
        },
    )

    assert resp["status"] == "success"
    assert resp["tool"] == "heal_playwright_selector"
    assert resp["result"]["healed_selector"] == "page.getByTestId('submit-pax')"
    assert resp["latency_ms"] >= 0


def test_heal_selector_verified_unique_status():
    """
    Validates that a uniquely matching element in the DOM is verified and accepted.
    """
    agent = UIHealingAgent()
    dom_snippet = """
    <div class="booking-summary">
        <button data-testid="complete-checkout" class="btn btn-primary">Complete Checkout</button>
    </div>
    """
    result = agent.heal_selector(
        broken_selector="#btn-checkout-v1",
        dom_snippet=dom_snippet,
        failure_message="TimeoutError: element not found",
        target_action="click",
    )

    assert result["status"] == "VERIFIED"
    assert result["verified"] is True
    assert result["match_count"] == 1
    assert result["healed_selector"] == "page.getByTestId('complete-checkout')"
    assert result["confidence_score"] >= 0.95
    assert "Verified: exactly one element in the markup of this snippet matches" in result["justification"]
    assert "Style sheets, sizes and page state are not checked" in result["justification"]
    assert "Review before use" in result["justification"]


def test_verified_text_says_style_sheets_are_not_checked_when_the_snippet_has_one():
    """
    A style block inside the snippet is not read either, so the result still says so.
    """
    result = UIHealingAgent().heal_selector(
        broken_selector="#btn-checkout-v1",
        dom_snippet=(
            "<style>.btn { color: red; }</style>"
            '<button data-testid="complete-checkout" class="btn">Complete Checkout</button>'
        ),
        failure_message="TimeoutError: element not found",
        target_action="click",
    )

    assert result["status"] == "VERIFIED"
    assert "Style sheets, sizes and page state are not checked" in result["justification"]


def test_heal_selector_rejects_ambiguous_matches():
    """
    Validates that when multiple elements match a candidate locator in the DOM,
    no locator is suggested: the status is AMBIGUOUS_MATCH and verified is False.
    """
    agent = UIHealingAgent()
    # Two identical buttons without unique testids or distinguishing text
    dom_snippet = """
    <div class="passenger-list">
        <div class="pax-row">
            <button class="btn-action">Cancel Reservation</button>
        </div>
        <div class="pax-row">
            <button class="btn-action">Cancel Reservation</button>
        </div>
    </div>
    """
    result = agent.heal_selector(
        broken_selector=".btn-action.pax-target-1",
        dom_snippet=dom_snippet,
        failure_message="Timeout waiting for .btn-action.pax-target-1",
        target_action="click",
    )

    assert result["status"] == "AMBIGUOUS_MATCH"
    assert result["verified"] is False
    assert result["match_count"] == 2
    assert result["healed_selector"] is None
    assert result["confidence_score"] == 0.0
    assert result["resilience_rating"] == "UNSAFE"
    assert "Ambiguous match rejected" in result["justification"]
    assert "No locator suggested" in result["justification"]


def test_heal_selector_failed_unrecoverable():
    """
    Validates that when no resilient semantic candidates can be identified in the DOM,
    the engine returns HEALING_FAILED with verified=False and 0 confidence.
    """
    agent = UIHealingAgent()
    dom_snippet = """
    <div class="empty-state-card">
        <!-- No buttons, links, inputs, or actionable elements -->
    </div>
    """
    result = agent.heal_selector(
        broken_selector="#missing-ghost-button",
        dom_snippet=dom_snippet,
        failure_message="Timeout waiting for #missing-ghost-button",
        target_action="click",
    )

    assert result["status"] == "HEALING_FAILED"
    assert result["verified"] is False
    assert result["match_count"] == 0
    assert result["healed_selector"] is None
    assert result["confidence_score"] == 0.0
    assert result["resilience_rating"] == "NONE"
    assert "No locator suggested" in result["justification"]


@pytest.mark.anyio
async def test_ui_healing_agent_async_ambiguous_rejection():
    """
    Validates async execution of UIHealingAgent when ambiguous matches are detected,
    ensuring HEALING_AMBIGUOUS_REJECTED event is emitted and status is REJECTED.
    """
    agent = UIHealingAgent()
    dom_snippet = """
    <div>
        <button>Select Seat</button>
        <button>Select Seat</button>
        <button>Select Seat</button>
    </div>
    """
    run = await agent.execute(
        task="Heal broken seat selection button",
        context={
            "broken_selector": "#seat-btn-row-12",
            "dom_snippet": dom_snippet,
            "target_action": "click",
        },
    )

    assert run.status == "REJECTED"
    assert any(e.event_type == "HEALING_AMBIGUOUS_REJECTED" for e in run.events)
    output = json.loads(run.output)
    assert output["status"] == "AMBIGUOUS_MATCH"
    assert output["verified"] is False
    assert output["match_count"] == 3


def test_count_matches_helper_locators():
    """
    Validates count_matches across different locator syntax families.
    """
    agent = UIHealingAgent()
    snippet = """
    <div>
        <button data-testid="pax-save">Save</button>
        <button>Confirm Booking</button>
        <a href="/faq">Help Center</a>
        <input placeholder="Flight Number (e.g. QA-101)" id="flight-num-inp" />
    </div>
    """
    assert agent.count_matches("page.getByTestId('pax-save')", snippet) == 1
    assert agent.count_matches("page.getByTestId('non-existent')", snippet) == 0
    assert agent.count_matches("page.getByRole('button', { name: 'Confirm Booking' })", snippet) == 1
    assert agent.count_matches("page.getByRole('link', { name: 'Help Center' })", snippet) == 1
    assert agent.count_matches("page.getByPlaceholder('Flight Number (e.g. QA-101)')", snippet) == 1
    assert agent.count_matches("page.locator('#flight-num-inp')", snippet) == 1


# --- A suggestion must be for the element that the broken selector names ---

_DELETE_BUTTON = '<button data-testid="delete-account" id="del" class="btn btn-danger">Delete account</button>'
_SEARCH_BUTTON = '<button data-testid="search-flights" class="btn btn-primary">Search flights</button>'

# Broken selectors of a search button, with the failure text Playwright would give.
_BROKEN_SEARCH_SELECTORS = [
    pytest.param("button.search-btn", "", id="css-class"),
    pytest.param("button.btn.search-btn", "Timeout 5000ms exceeded", id="shared-style-class"),
    pytest.param("#searchBtn", "", id="camel-case-id"),
    pytest.param("form > button[data-testid='search-btn']", "", id="css-attribute"),
    pytest.param("//form/button[contains(@class, 'search')]", "", id="xpath-class"),
    pytest.param("//button[normalize-space()='Search']", "", id="xpath-text"),
    pytest.param("page.getByRole('button', { name: 'Search' })", "", id="role"),
    pytest.param('page.locator("button.search-btn").first()', "", id="playwright-locator"),
    pytest.param(
        "//div[2]/form/div[3]/button[1]",
        "TimeoutError: locator.click: Timeout 5000ms exceeded.\n  - waiting for getByRole('button', { name: 'Search' })",
        id="position-with-named-failure",
    ),
]


def _assert_not_suggested(result, text):
    for key in ("healed_selector", "code_replacement", "alternatives", "justification"):
        assert text not in str(result[key]).lower(), f"{key} offers {result[key]}"


@pytest.mark.parametrize("dom", [_DELETE_BUTTON + _SEARCH_BUTTON, _SEARCH_BUTTON + _DELETE_BUTTON])
@pytest.mark.parametrize("broken_selector, failure_message", _BROKEN_SEARCH_SELECTORS)
def test_broken_search_button_gives_the_search_button(broken_selector, failure_message, dom):
    result = UIHealingAgent().heal_selector(broken_selector, dom, failure_message)

    assert result["status"] == "VERIFIED"
    assert result["healed_selector"] == "page.getByTestId('search-flights')"
    _assert_not_suggested(result, "delete")


@pytest.mark.parametrize("broken_selector, failure_message", _BROKEN_SEARCH_SELECTORS)
def test_broken_search_button_never_gives_the_delete_button(broken_selector, failure_message):
    result = UIHealingAgent().heal_selector(broken_selector, _DELETE_BUTTON, failure_message)

    assert result["status"] == "NEEDS_REVIEW"
    assert result["verified"] is False
    assert result["healed_selector"] is None
    assert result["code_replacement"] == ""
    assert result["confidence_score"] == 0.0
    assert "Needs review" in result["justification"]
    _assert_not_suggested(result, "delete")


@pytest.mark.parametrize(
    "verb", ["Destroy", "Wipe", "Purge", "Decline", "Reject", "Void", "Disable", "Withdraw", "Uninstall"]
)
def test_destructive_verb_must_be_in_the_broken_selector(verb):
    dom = f"<button>{verb} account</button>"
    result = UIHealingAgent().heal_selector("#account-btn", dom, "")
    named = UIHealingAgent().heal_selector(f"#{verb.lower()}-account-btn", dom, "")

    assert result["status"] == "NEEDS_REVIEW"
    assert result["healed_selector"] is None
    assert named["status"] == "VERIFIED"


@pytest.mark.parametrize(
    "broken_selector, failure_message, dom",
    [
        # The selector says only where the element was, so nothing can be compared.
        pytest.param("//div[2]/form/div[3]/button[1]", "Timeout", _SEARCH_BUTTON, id="position-only"),
        pytest.param("button.btn.btn-primary", "", _SEARCH_BUTTON, id="style-only"),
        pytest.param("#search-panel button", "", _SEARCH_BUTTON, id="only-the-ancestor-is-named"),
        # A longer name with an action the broken selector does not have.
        pytest.param("#search", "", '<button data-testid="delete-search">Delete search</button>', id="other-action"),
        pytest.param("#cancel-booking", "", '<button data-testid="confirm-booking">Confirm</button>', id="other-verb"),
        pytest.param("#leg-1-date", "", '<input id="leg-2-date" placeholder="Leg 2 date" />', id="other-number"),
        # The name is on another kind of element.
        pytest.param("button.search-btn", "", '<input data-testid="search" placeholder="Search" />', id="other-kind"),
        # The selector and the failure text name different elements.
        pytest.param(
            ".search-btn", "waiting for getByRole('button', { name: 'Pay' })", _SEARCH_BUTTON, id="conflicting-failure"
        ),
        # Two elements carry the name.
        pytest.param(
            "#search", "", _SEARCH_BUTTON + '<button data-testid="search-hotels">Search hotels</button>', id="two-named"
        ),
        pytest.param(
            "#search", "", '<button data-testid="s-1">Search</button><button>Search</button>', id="two-same-text"
        ),
    ],
)
def test_unclear_match_needs_review(broken_selector, failure_message, dom):
    result = UIHealingAgent().heal_selector(broken_selector, dom, failure_message)

    assert result["status"] == "NEEDS_REVIEW"
    assert result["verified"] is False
    assert result["healed_selector"] is None
    assert result["confidence_score"] == 0.0


def test_exact_name_wins_over_a_longer_name():
    dom = _SEARCH_BUTTON + '<button data-testid="go">Search</button>'
    result = UIHealingAgent().heal_selector("#search-btn", dom)

    assert result["status"] == "VERIFIED"
    assert result["healed_selector"] == "page.getByTestId('go')"


@pytest.mark.anyio
async def test_needs_review_run_is_rejected():
    run = await UIHealingAgent().execute(
        task="Suggest a locator", context={"broken_selector": "button.search-btn", "dom_snippet": _DELETE_BUTTON}
    )

    assert run.status == "REJECTED"
    event = next(e for e in run.events if e.event_type == "HEALING_NEEDS_REVIEW")
    assert event.description.startswith("No locator suggested: NEEDS_REVIEW")
    assert json.loads(run.output)["status"] == "NEEDS_REVIEW"


# --- The suggested code must be one valid JavaScript statement ---

_NASTY_TEXTS = [
    "\n  Search\n  flights\n",
    "Search\r\nflights",
    "Search\tflights",
    "Search's",
    'Search "now"',
    "Search \\",
    "\\Search\\path\\",
    "Search \\' + alert(1) + \\'",
    "Search ${now} `x`",
    "Search */ // <!--",
    "Search\u2028flights",
    "Search\u2029",
    "Search\u00a0flights",
    "Search\u200b",
    "Search\x7f\x1b",
    "Search & <b>save</b>",
    "Search \U0001f50d",
    "\u0391\u03bd\u03b1\u03b6\u03ae\u03c4\u03b7\u03c3\u03b7 Search",
    "Search } }); //",
    "Search >> nth=0",
]
_NASTY_IDS = [
    "1search",
    "search.now:1",
    "search,b",
    "search now",
    "search>>b",
    "search]",
    "search'x",
    'search"x',
    "search\\",
]
_USABLE_ACTIONS = [
    "click",
    " click ",
    "click()",
    "fill('ATH')",
    'fill("it\'s")',
    "press('Enter')",
    "click({ force: true })",
]
_UNUSABLE_ACTIONS = [
    "",
    " ",
    "press Enter",
    "click;",
    "click();",
    "clickk",
    "constructor",
    "fill",
    "fill()",
    "fill('ATH'",
    "fill('ATH'))",
    "fill('a\nb')",
    "fill('a\\')",
    "fill('a',)",
    "fill(,'a')",
    "fill('a' 'b')",
    "fill(name)",
    "fill(`a`)",
    "fill('\\x')",
    "press('Enter'); page.close(",
    "click('a')",
    "click(12abc)",
    "click().click()",
    "\nclick()\n//",
    "click" * 200,
]


def _js_problem(code):
    """Why ``code`` is not 'await page.<locator>.<action>;' in valid JavaScript, or None. No Node needed."""
    string = r"""'(?:[^'\\\n\r]|\\[\\'"nrtbf]|\\u[0-9a-f]{4})*'|"(?:[^"\\\n\r]|\\[\\'"nrtbf]|\\u[0-9a-f]{4})*\""""
    without_strings = re.sub(string, "S", code)
    if set(without_strings) & set("'\"`\\\n\r"):
        return "a string is not closed or escaped"
    options = r"\{ [a-z]+: (?:S|true|false)(?:, [a-z]+: (?:S|true|false))* \}"
    call = rf"[A-Za-z]+\((?:S|{options})?(?:, {options})?\)"
    return None if re.fullmatch(rf"await page\.{call}\.{call};", without_strings) else "not a chain of two calls"


def _assert_parses(codes):
    problems = {code: problem for code in codes if (problem := _js_problem(code))}
    assert problems == {}
    node = shutil.which("node")
    if node:  # A second opinion where Node is installed; the check above always runs.
        script = (
            "for (const code of JSON.parse(require('fs').readFileSync(0, 'utf8')))"
            " { try { new Function('page', 'return (async () => {' + code + '\\n})') }"
            " catch (error) { console.log(JSON.stringify(code), error.message) } }"
        )
        run = subprocess.run(
            [node, "-e", script], input=json.dumps(codes), capture_output=True, text=True, timeout=60, check=False
        )
        assert (run.returncode, run.stdout, run.stderr) == (0, "", "")


def test_the_javascript_check_finds_broken_code():
    for code in (
        "await page.getByTestId('a\nb').click();",
        "await page.getByTestId('save\\path\\').click();",
        "await page.getByTestId('a').();",
        "await page.getByTestId('a').press Enter();",
        "await page.getByTestId('it's').click();",
    ):
        assert _js_problem(code), code


def _nasty_snippets():
    for text in _NASTY_TEXTS:
        attr, body = html.escape(text), html.escape(text, quote=False)
        yield "#search-btn", f"<button>{body}</button>", "click"
        yield "#search-btn", f'<button aria-label="{attr}"><svg></svg></button>', "click"
        yield "#search-btn", f'<button data-testid="{attr}">Go</button>', "click"
        yield "#search", f'<input placeholder="{attr}">', "fill('ATH')"
        yield "#search", f'<h2 class="title">{body}</h2>', "click"
    for el_id in _NASTY_IDS:
        yield "#search-btn", f'<button id="{html.escape(el_id)}"><img></button>', "click"


def test_suggested_code_always_parses():
    codes = []
    for broken_selector, dom, action in _nasty_snippets():
        result = UIHealingAgent().heal_selector(broken_selector, dom, target_action=action)
        assert result["verified"] == (result["status"] == "VERIFIED") == bool(result["code_replacement"]), dom
        codes += [result["code_replacement"]] if result["verified"] else []
        codes += [f"await {locator}.click();" for locator in result["candidates"] + result["alternatives"]]
    for action in _USABLE_ACTIONS:
        result = UIHealingAgent().heal_selector("#search", '<input id="search" placeholder="Search">', "", action)
        assert result["status"] == "VERIFIED", action
        codes.append(result["code_replacement"])
    assert len(codes) > 150
    _assert_parses(codes)


@pytest.mark.parametrize(
    "dom, locator",
    [
        ("<button>\n  Search\n  flights\n</button>", "page.getByRole('button', { name: 'Search flights' })"),
        ("<button>Search's</button>", r"page.getByRole('button', { name: 'Search\'s' })"),
        ("<button>Search \\</button>", r"page.getByRole('button', { name: 'Search \\' })"),
        ("<button>Search &amp; Pay</button>", "page.getByRole('button', { name: 'Search & Pay' })"),
        ('<button data-testid="search\nx">Go</button>', r"page.getByTestId('search\nx')"),
        ('<button data-testid="search\\path\\">Go</button>', r"page.getByTestId('search\\path\\')"),
        ('<button id="1search"><img></button>', """page.locator('[id="1search"]')"""),
        ('<button id="search.a:1"><img></button>', """page.locator('[id="search.a:1"]')"""),
        # The accessible name is the label, not the text.
        ('<button aria-label="Search">Go</button>', "page.getByRole('button', { name: 'Search' })"),
        ("<button><b>Search</b> <i>flights</i></button>", "page.getByRole('button', { name: 'Search flights' })"),
        ('<button><svg aria-hidden="true"/> Search</button>', "page.getByRole('button', { name: 'Search' })"),
    ],
)
def test_names_are_escaped_and_read_like_playwright(dom, locator):
    result = UIHealingAgent().heal_selector("#search-btn", dom)
    assert (result["status"], result["healed_selector"]) == ("VERIFIED", locator)


@pytest.mark.parametrize("action", _UNUSABLE_ACTIONS)
def test_unusable_action_gives_no_code(action):
    result = UIHealingAgent().heal_selector("#search", '<input id="search" placeholder="Search">', "", action)

    assert result["status"] == "NEEDS_REVIEW"
    assert (result["verified"], result["healed_selector"], result["code_replacement"]) == (False, None, "")
    assert "action" in result["justification"]


@pytest.mark.parametrize(
    "action, element",
    [
        ("fill('ATH')", '<button data-testid="search">Search</button>'),
        ("check()", '<button data-testid="search">Search</button>'),
        ("fill('ATH')", '<input type="checkbox" data-testid="search">'),
        ("selectOption('a')", '<input data-testid="search">'),
    ],
)
def test_action_must_suit_the_element(action, element):
    result = UIHealingAgent().heal_selector("[data-testid='search'] >> #search", element, "", action)

    assert result["status"] == "NEEDS_REVIEW"
    assert result["code_replacement"] == ""


# --- "Exactly 1 matching element" must hold by Playwright's rules ---

_PLAIN = "<button>Search</button>"


@pytest.mark.parametrize(
    "dom, reason",
    [
        pytest.param(_PLAIN + '<button aria-label="Search"><svg/></button>', "matched 2 elements", id="aria-label"),
        pytest.param(_PLAIN + "<button>SEARCH</button>", "2 elements", id="other-case"),
        pytest.param(_PLAIN + "<button> <span>Search</span> </button>", "matched 2 elements", id="nested-text"),
        pytest.param(_PLAIN + '<button><img alt="Search"></button>', "2 elements", id="image-name"),
        pytest.param(_PLAIN + '<input type="submit" value="Search">', "matched 2 elements", id="input-button"),
        pytest.param(_PLAIN + '<div role="button">Search</div>', "matched 2 elements", id="role-button"),
        pytest.param(_PLAIN + "<button>Sea&#8203;rch</button>", "matched 2 elements", id="zero-width-space"),
        pytest.param(
            '<button data-testid="go">Search</button><button aria-label="Search"></button>', "2 elements", id="test-id"
        ),
        pytest.param(
            _PLAIN + '<span id="l">Search</span><button aria-labelledby="l">Go</button>', "label", id="labelled-by"
        ),
        pytest.param("<button>Search<b>flights</b></button>", "found no locator", id="space-depends-on-styles"),
        pytest.param("<button>Search <span hidden>old</span></button>", "found no locator", id="hidden-part"),
        pytest.param(
            '<button aria-label="Search" style="display: contents"></button>', "found no locator", id="display-contents"
        ),
        pytest.param(
            '<button style="font-size:0"><span style="display:contents">Search</span></button>',
            "found no locator",
            id="display-contents-child-without-size",
        ),
        pytest.param(
            '<div style="transform:scale(0)"><button><b><i style="display: contents">Search</i></b></button></div>',
            "found no locator",
            id="display-contents-deeper-child-without-size",
        ),
        pytest.param('<div hidden><button data-testid="search">Search</button></div>', "hidden", id="hidden"),
        pytest.param('<template><button data-testid="search">Search</button></template>', "hidden", id="template"),
        pytest.param("<button>Search", "found no locator", id="not-closed"),
        pytest.param('<!--><button data-testid="search">Search</button>-->', "another way", id="unsure-markup"),
        pytest.param("<div>" * 80 + '<button data-testid="search">Search</button>', "another way", id="too-deep"),
    ],
)
def test_doubtful_count_is_never_verified(dom, reason):
    result = UIHealingAgent().heal_selector("#search-btn", dom)

    # Two elements for the same locator keep the older status, which also suggests nothing.
    same_locator = reason.startswith("matched")
    assert result["status"] == ("AMBIGUOUS_MATCH" if same_locator else "NEEDS_REVIEW"), result["justification"]
    assert (result["verified"], result["healed_selector"], result["code_replacement"]) == (False, None, "")
    assert result["confidence_score"] == 0.0
    assert reason in result["justification"]


@pytest.mark.parametrize(
    "style",
    [
        "border: none",
        "outline:none;background:none;list-style:none",
        "overflow: hidden",
        "border-collapse: collapse",
        "opacity: 0",
        "display: block",
        "visibility: visible",
        "display: none; display: block",
        "display: none; display: block !important; display: none",
        "visibility: hidden; visibility: visible",
        "--display: none",
        "content-visibility: auto",
        "all: unset; cursor: pointer",
        "color: #FFF; background-color: rgba(0, 0, 0, .5); margin: 0 -4px !important",
        "font: bold 12px/1.5 'Open Sans', &quot;Segoe UI&quot;, sans-serif",
        "display: flex; flex: 1 1 0%; gap: 8px; align-items: center",
        "DISPLAY: grid;\n  grid-template-columns: repeat(2, minmax(0, 1fr));\n",
        "width: calc(100% - (2 * var(--gap))); --gap: 4px",
        "background: url(https://example.com/a.png?v=1) no-repeat; -webkit-box-shadow: none",
        "",
    ],
)
def test_a_style_that_hides_nothing_does_not_stop_the_suggestion(style):
    """The words "none", "hidden" and "collapse" hide an element only as the value of the right property."""
    agent = UIHealingAgent()
    button = f'<button style="{style}">Search</button>'
    for dom in (button, f'<div style="{style}"><p><button>Search</button></p></div>'):
        result = agent.heal_selector("#search-btn", dom)
        assert result["status"] == "VERIFIED"
        assert result["healed_selector"] == "page.getByRole('button', { name: 'Search' })"


@pytest.mark.parametrize(
    "style",
    [
        "display:none",
        "color: red; DISPLAY : None ;",
        "display: none ! important; display: block",
        "display: block; display: none",
        "display: none; display: blok",
        "display:/* off */none",
        "visibility: hidden",
        "visibility: collapse",
        "visibility: visible; visibility: hidden",
        "content-visibility: hidden",
        "background: url(it's.png); display: none",
        "display: var(--shown)",
        "display: table-column",
        "display: table-column-group",
        "@media x{} display:none",
        "@x{a:b}display:none",
        "display:none;display:bloc\u212a",
        "content:url(a.png)",
        "content: 'x' / 'y'",
    ],
)
def test_a_style_that_hides_the_element_needs_review(style):
    agent = UIHealingAgent()
    button = f'<button style="{style}">Search</button>'
    for dom in (button, f'<div style="{style}"><p><button>Search</button></p></div>'):
        result = agent.heal_selector("#search-btn", dom)
        assert (result["status"], result["healed_selector"]) == ("NEEDS_REVIEW", None)
        assert "hidden" in result["justification"]


@pytest.mark.parametrize(
    "style",
    [
        "/* display: none */",
        "color: red /* old",
        "background: url(data:image/png;display:none)",
        "font-family: 'a;display:none'",
        "font-family: 'a",
        "font-family: 'a\nb'",
        "font-family: caf\u00e9",
        "display: 'none'",
        "display: blok",
        "display: block flow",
        "visibility: shown",
        "all: none",
        "@x",
        "{}",
        "color: {a}",
        "c\\olor: red",
        "color: red\\",
        "width: calc((1px)",
        "width: 1px)",
        "width: [1px]",
        "color",
        "color:",
        ": red",
        "*color: red",
        "color: red: blue",
        "color: red !ie",
        "color: red !important !important",
        "<!-- color: red -->",
        "color:\u00a0red",
        "color: red\u000b",
    ],
)
def test_a_style_outside_the_plain_form_needs_review(style):
    """The reader does not guess: what is not a list of plain pairs, or has an unknown value, stays unsettled."""
    agent = UIHealingAgent()
    button = f'<button style="{style}">Search</button>'
    for dom in (button, f'<div style="{style}"><p><button>Search</button></p></div>'):
        result = agent.heal_selector("#search-btn", dom)
        assert (result["status"], result["healed_selector"]) == ("NEEDS_REVIEW", None)


@pytest.mark.parametrize(
    "outer, inner, status",
    [
        ("visibility: hidden", "visibility: visible", "VERIFIED"),
        ("visibility: hidden", "visibility: inherit", "NEEDS_REVIEW"),
        ("visibility: hidden", "visibility: visible; all: unset", "NEEDS_REVIEW"),
        ("display: none", "display: block; visibility: visible", "NEEDS_REVIEW"),
        ("content-visibility: hidden", "visibility: visible", "NEEDS_REVIEW"),
    ],
)
def test_only_visibility_can_be_turned_on_again_inside(outer, inner, status):
    dom = f'<div style="{outer}"><p><button style="{inner}">Search</button></p></div>'
    assert UIHealingAgent().heal_selector("#search-btn", dom)["status"] == status


def test_content_with_a_text_on_a_child_needs_review():
    """With "content" the page can give the child another name than its text."""
    dom = "<button><span style=\"content: 'x' / 'y'\">Search</span></button>"
    assert UIHealingAgent().heal_selector("#search-btn", dom)["status"] == "NEEDS_REVIEW"


def test_a_visible_part_of_a_hidden_part_is_not_in_the_name():
    dom = '<button>Search <i style="visibility: hidden"><b style="visibility: visible">old</b></i></button>'
    assert UIHealingAgent().heal_selector("#search-btn", dom)["status"] == "NEEDS_REVIEW"


@pytest.mark.parametrize(
    "dom, locator",
    [
        ("<button>Search</button>", "page.getByRole('button', { name: 'Search' })"),
        ('<a href="/search" data-testid="search">Search</a>', "page.getByTestId('search')"),
        ('<input placeholder="Search">', "page.getByPlaceholder('Search')"),
    ],
)
def test_press_can_target_a_button_a_link_or_a_field(dom, locator):
    result = UIHealingAgent().heal_selector(".search", dom, target_action="press('Enter')")
    assert result["code_replacement"] == f"await {locator}.press('Enter');"


@pytest.mark.parametrize("action", ["fill('ATH')", "type('ATH')", "pressSequentially('ATH')"])
def test_typing_a_text_still_targets_a_field(action):
    dom = '<button>Search</button><input placeholder="Search">'
    result = UIHealingAgent().heal_selector(".search", dom, target_action=action)
    assert result["healed_selector"] == "page.getByPlaceholder('Search')"


def _button(test_id, text="Go"):
    return f'<button data-testid="{test_id}">{text}</button>'


@pytest.mark.parametrize(
    "broken_selector, dom",
    [
        ("#flight-101-seat-12", _button("flight-101-seat-13")),
        ("#flight-101-seat-12", _button("flight-101")),
        ("#flight-101-seat-12", _button("seat-12")),
        ("#seat-12-flight-101", _button("seat-101-flight-12")),
        ("#row-1-col-2", _button("row-2-col-1")),
        ("#row-1-col-2", _button("col-1-row-2")),
        ("#seat-12", _button("row-12-seat-13")),
        ("#seat-12", _button("seat", "Seat")),
        ("#seat-12", _button("seat-112")),
        ("#seat-12a", _button("seat-12b")),
        ("#seat12", _button("seat-1-2")),
        ("#gate-1-1", _button("gate-1")),
        ("#plan-v1", _button("plan-v2")),
        ("#option-a", _button("option-b")),
        # One name fits, another name of the same element speaks against it.
        ("#book-12", '<button data-testid="book-13" title="Book 12">Go</button>'),
        ("text=Book 12", '<button class="b">Book 13 of 12</button>'),
        ("//button[text()='Seat A']", _button("seat", "Seat B")),
        ("//button[text()='Flight 101']", _button("go", "Flight 102")),
        ("page.getByRole('button', { name: 'Seat 12', exact: true })", _button("s", "Seat 12B")),
        ("page.getByLabel('Email 2')", '<input data-testid="email-1" placeholder="Email 2">'),
        (".seat.a", '<button class="seat b" data-testid="q">Go</button>'),
        # Other words, or the same words in another order.
        ("#paris-london", _button("london-paris")),
        ("#login", _button("no-login")),
        ("text=Accept", _button("x", "Don't accept")),
        ("page.getByText('Don\\'t save')", _button("save", "Save")),
        ("input#name", '<input data-testid="last-name">'),
        ("input#email", '<input data-testid="email-confirm">'),
    ],
)
def test_a_similar_neighbour_is_not_suggested(broken_selector, dom):
    result = UIHealingAgent().heal_selector(broken_selector, dom)

    assert (result["status"], result["healed_selector"]) == ("NEEDS_REVIEW", None)
    assert result["code_replacement"] == ""


@pytest.mark.parametrize(
    "broken_selector, test_id",
    [
        ("#flight-101-seat-12", "flight-101-seat-12-btn"),
        ("#seat-btn-12", "seat-12"),
        ("#seat12", "seat-12"),
        ("#btn-checkout-v1", "complete-checkout"),
        ("#row-3 .book-12", "book-12"),
    ],
)
def test_the_same_numbers_are_suggested(broken_selector, test_id):
    dom = f'<div id="row-3">{_button(test_id)}{_button("other-7")}</div>'
    result = UIHealingAgent().heal_selector(broken_selector, dom)

    assert result["healed_selector"] == f"page.getByTestId('{test_id}')"


_CARD = '<div data-testid="card">Paris <button data-testid="book">Book</button></div>'
_CARD_BUTTON = '<button data-testid="card">Card</button>'


@pytest.mark.parametrize(
    "broken_selector",
    [
        "page.getByTestId('card').filter({ hasText: 'Paris' }).getByRole('button', { name: 'Book' })",
        "page.getByTestId('card').filter({ hasText: 'Paris' }).locator('button.book').first()",
        "page.getByTestId('card').getByText('Book').nth(0).click()",
        "[data-testid='card'] >> text=Book",
        "//div[@data-testid='card']//button[text()='Book']",
    ],
)
def test_the_last_step_of_a_chain_is_the_target(broken_selector):
    result = UIHealingAgent().heal_selector(broken_selector, _CARD)
    assert result["healed_selector"] == "page.getByTestId('book')"

    # The element that only the first step names is never the target.
    assert UIHealingAgent().heal_selector(broken_selector, _CARD_BUTTON)["status"] == "NEEDS_REVIEW"


@pytest.mark.parametrize(
    "broken_selector",
    [
        "page.locator('#card').filter({ hasText: 'Paris' })",
        "page.locator('#card').filter({ hasText: 'Paris' }).locator('button')",
        "page.locator('#card').filter({ has: page.locator('#x') }).first()",
        "page.locator('#x').filter({ has: page.locator('#card') })",
        "page.locator('#x', { has: page.locator('#card') })",
        "page.locator('#card').nth(2)",
        "page.locator('#x').and(page.locator('#card'))",
        "page.locator('#x').or(page.locator('#card'))",
        "page.locator('#card').locator('..')",
        "page.locator('#card').contentFrame().getByText('Card')",
        "page.frameLocator('#frame').locator('#card')",
        "page.getByTestId('card-' + id)",
        "page.getByTestId(`card-${id}`)",
        "page.getByRole('button', { name: /card|pay/ })",
        "page.get_by_test_id('card').nth(2)",
        "iframe >> #card",
        "#card >> nth=1",
        "#card, #pay",
        "#card + .card",
        "div:has([data-testid='card'])",
        ":is(#card, #pay)",
        "//div[button[@id='card']]",
        "//button[@id='card'][2]",
        "(//button[@id='card'])[2]",
        "//button[@id='card' or @id='pay']",
        "//*[@id='card']/ancestor::div[@id='card']",
        "document.querySelectorAll('#card')[1]",
    ],
)
def test_a_chain_that_is_not_read_for_certain_needs_review(broken_selector):
    """Also when the unclear locator is only in the failure text."""
    for selector, failure in ((broken_selector, ""), ("#card", f"waiting for {broken_selector}")):
        if failure and "page." in failure:
            failure = failure.replace("page.", "", 1)
        result = UIHealingAgent().heal_selector(selector, _CARD_BUTTON, failure)
        assert (result["status"], result["healed_selector"]) == ("NEEDS_REVIEW", None), (selector, failure)


@pytest.mark.parametrize(
    "broken_selector, dom",
    [
        (
            "tr#row-3 .delete-btn",
            '<table><tr id="row-4"><td><button class="delete-btn">Delete</button></td></tr></table>',
        ),
        (".row-3 .book", '<div class="row-4"><button class="book">Book</button></div>'),
        ("#card-3 >> text=Book", '<div id="card-4"><button>Book</button></div>'),
        ("#departure .date", '<div id="return"><input class="date" placeholder="Date"></div>'),
        (
            "page.getByTestId('card').filter({ hasText: 'Paris' }).getByRole('button', { name: 'Book' })",
            '<div data-testid="card">London <button>Book</button></div>',
        ),
        (
            "page.getByRole('listitem').filter({ hasText: 'Card 1' }).getByRole('button', { name: 'Book' })",
            "<ul><li>Card 1</li><li>Card 12 <button>Book</button></li></ul>",
        ),
        (
            "//tr[contains(., 'Paris')]//button[text()='Book']",
            "<table><tr><td>Paris</td></tr><tr><td>London <button>Book</button></td></tr></table>",
        ),
    ],
)
def test_the_same_button_in_another_row_or_card_needs_review(broken_selector, dom):
    result = UIHealingAgent().heal_selector(broken_selector, dom)
    assert (result["status"], result["healed_selector"]) == ("NEEDS_REVIEW", None)


@pytest.mark.parametrize(
    "broken_selector, dom",
    [
        (
            "page.getByRole('row').filter({ hasText: 'Ann' }).getByRole('button', { name: 'Edit' })",
            "<table><tr><td>Ann</td><td><button>Edit</button></td></tr></table>",
        ),
        (
            "page.getByTestId('card').filter({ hasText: 'Paris' }).getByRole('button', { name: 'Book' })",
            '<div data-testid="card"><h3>Paris</h3><button>Book</button></div>',
        ),
        (
            "page.getByRole('listitem').filter({ hasText: 'Pari' }).getByRole('button', { name: 'Book' })",
            "<ul><li>Paris <button>Book</button></li></ul>",
        ),
    ],
)
def test_a_place_that_the_check_did_not_find_is_not_called_missing(broken_selector, dom):
    """The element is in the named place, but the check compares whole words of the joined text."""
    result = UIHealingAgent().heal_selector(broken_selector, dom)

    assert (result["status"], result["healed_selector"]) == ("NEEDS_REVIEW", None)
    assert "the snippet does not clearly show the element inside" in result["justification"]


_FIELDS = ('<textarea data-testid="comments"></textarea>', '<div contenteditable data-testid="comment-tool"></div>')


@pytest.mark.parametrize(
    "broken_selector, action, parts",
    [
        ("#comment", "fill('x')", _FIELDS),
        ("#seat-12", "click", (_button("seat-12-info"), _button("s12"))),
        ("#seat-12", "click", (_button("seat-12-info"), "<button>s12</button>")),
    ],
)
def test_a_longer_name_needs_review_beside_another_close_name(broken_selector, action, parts):
    for dom in ("".join(parts), "".join(reversed(parts))):
        result = UIHealingAgent().heal_selector(broken_selector, dom, target_action=action)
        assert (result["status"], result["healed_selector"]) == ("NEEDS_REVIEW", None), dom
        assert (
            "a wanted name does not fit exactly, and another element of the same kind has "
            "a name with the same number or a word that starts the same."
        ) in result["justification"]


@pytest.mark.parametrize(
    "broken_selector, test_id, other",
    [
        ("#save", "save-draft", "cancel"),
        ("#seat-12", "seat-12-info", "seat-13"),
        ("#seat-12", "seat-12", "s12"),
        ("#comment", "comment", "comments"),
    ],
)
def test_other_names_do_not_stop_the_suggestion(broken_selector, test_id, other):
    result = UIHealingAgent().heal_selector(broken_selector, _button(test_id) + _button(other))
    assert result["healed_selector"] == f"page.getByTestId('{test_id}')"


@pytest.mark.parametrize(
    "broken_selector, dom, test_id",
    [
        (".comment", '<button class="comment" data-testid="add">Go</button>' + _button("comments"), "add"),
        ("#signin", _button("sign-in") + _button("signins"), "sign-in"),
    ],
)
def test_a_whole_name_in_a_class_or_in_joined_words_is_not_a_longer_name(broken_selector, dom, test_id):
    result = UIHealingAgent().heal_selector(broken_selector, dom)
    assert result["healed_selector"] == f"page.getByTestId('{test_id}')", result["justification"]


def test_free_text_in_the_failure_message_is_not_a_selector():
    failure = "waiting for getByTestId('book') to be visible\n - waiting for element to be visible, enabled and stable"
    assert UIHealingAgent().heal_selector("#book", _CARD, failure)["status"] == "VERIFIED"


@pytest.mark.parametrize("action", ["fill('x')", "type('x')", "pressSequentially('x')"])
@pytest.mark.parametrize(
    "attribute, status",
    [
        ("contenteditable", "VERIFIED"),
        ('contenteditable="true"', "VERIFIED"),
        ('contenteditable="plaintext-only"', "VERIFIED"),
        ('contenteditable="false"', "NEEDS_REVIEW"),
    ],
)
def test_an_editable_element_is_a_field(action, attribute, status):
    dom = f'<div {attribute} data-testid="comment"></div>'
    assert UIHealingAgent().heal_selector("#comment", dom, target_action=action)["status"] == status


def _choice(role, text="News", test_id="news", more=""):
    return f'<div role="{role}" aria-checked="false" data-testid="{test_id}"{more}>{text}</div>'


@pytest.mark.parametrize("role", ["checkbox", "radio", "switch"])
@pytest.mark.parametrize("action", ["check()", "click()", "isChecked()"])
def test_a_custom_choice_control_is_found_by_its_role(role, action):
    selector = f"page.getByRole('{role}', {{ name: 'News' }})"
    for dom in (
        _choice(role),
        _choice(role) + _choice(role, "Offers", "offers"),
        _choice(role) + _button("news-button"),
    ):
        result = UIHealingAgent().heal_selector(selector, dom, target_action=action)
        assert result["code_replacement"] == f"await page.getByTestId('news').{action};", result["justification"]


@pytest.mark.parametrize(
    "broken_selector, action, dom",
    [
        # Another role than the wanted one, or a wanted field that is not surely this control.
        ("page.getByRole('radio', { name: 'News' })", "check", _choice("checkbox")),
        ("page.getByRole('switch', { name: 'News' })", "check", '<input type="checkbox" data-testid="news">'),
        ("page.getByRole('checkbox', { name: 'News' })", "click", '<input data-testid="news">'),
        ("page.getByRole('textbox', { name: 'News' })", "click", _choice("checkbox")),
        ("page.getByRole('textbox', { name: 'News' })", "click", '<input type="checkbox" data-testid="news">'),
        ("page.getByPlaceholder('News')", "click", _choice("checkbox")),
        ("input#news", "check", _choice("checkbox")),
        # Playwright does not read a role in capitals.
        ("page.getByRole('checkbox', { name: 'News' })", "check", _choice("CHECKBOX")),
        # Actions that do not work on the control.
        ("page.getByRole('checkbox', { name: 'News' })", "fill('x')", _choice("checkbox")),
        ("page.getByRole('checkbox', { name: 'News' })", "type('x')", _choice("checkbox")),
        ("page.getByRole('radio', { name: 'News' })", "uncheck", _choice("radio")),
        ("page.getByRole('radio', { name: 'News' })", "setChecked(false)", _choice("radio")),
        ("page.getByRole('radio', { name: 'News' })", "uncheck", '<input type="radio" data-testid="news">'),
        # The name is not surely the wanted one, or two controls have it.
        ("page.getByRole('checkbox', { name: 'News' })", "check", _choice("checkbox", "Confirm news", "confirm-news")),
        ("page.getByRole('checkbox', { name: 'News' })", "check", _choice("checkbox", "No news", "no-news")),
        (
            "page.getByRole('checkbox', { name: 'News' })",
            "check",
            _choice("checkbox") + _choice("checkbox", test_id="n2"),
        ),
        ("page.getByRole('checkbox', { name: 'News' })", "check", _choice("checkbox") + _choice("switch", "News", "s")),
        ("page.getByRole('checkbox', { name: 'News' })", "check", _choice("checkbox", more=" hidden")),
        (
            "page.getByRole('checkbox', { name: 'Comment' })",
            "check",
            _choice("checkbox", "Comment tool", "comment-tool") + '<input type="checkbox" data-testid="comments">',
        ),
    ],
)
def test_a_doubtful_choice_control_needs_review(broken_selector, action, dom):
    result = UIHealingAgent().heal_selector(broken_selector, dom, target_action=action)
    assert (result["status"], result["healed_selector"]) == ("NEEDS_REVIEW", None), result["healed_selector"]
    assert result["code_replacement"] == ""


_OPTIONS = (
    '<select data-testid="cabin"><option data-testid="economy" value="E">Economy</option><optgroup label="More">'
    '<option data-testid="first" id="first-option">First</option></optgroup></select>'
)


@pytest.mark.parametrize(
    "action", ["textContent()", "innerText()", "getAttribute('value')", "isEnabled()", "isDisabled()"]
)
@pytest.mark.parametrize(
    "broken_selector, test_id",
    [
        ("#economy", "economy"),
        ("page.getByRole('option', { name: 'Economy' })", "economy"),
        ("page.getByText('First')", "first"),
    ],
)
def test_an_option_with_its_own_test_id_can_be_read(broken_selector, test_id, action):
    result = UIHealingAgent().heal_selector(broken_selector, _OPTIONS, target_action=action)
    assert result["code_replacement"] == f"await page.getByTestId('{test_id}').{action};", result["justification"]
    assert result["alternatives"] == []


@pytest.mark.parametrize("action", ["click", "", "hover()", "isVisible()", "isHidden()", "check()", "press('Enter')"])
def test_an_option_is_never_suggested_for_another_action(action):
    result = UIHealingAgent().heal_selector("#economy", _OPTIONS, target_action=action)
    assert (result["status"], result["healed_selector"]) == ("NEEDS_REVIEW", None)
    assert (result["code_replacement"], result["alternatives"]) == ("", [])


@pytest.mark.parametrize(
    "dom",
    [
        # No test id of its own, or one that is not unique.
        '<select><option id="economy">Economy</option></select>',
        '<select><option data-testid="economy">A</option><option data-testid="economy">B</option></select>',
        '<select><option data-testid="a">Economy</option><option data-testid="b">Economy</option></select>',
        # Hidden, outside the page, or in markup that a browser reads in another way.
        '<select hidden><option data-testid="economy">Economy</option></select>',
        '<select><option data-testid="economy" hidden>Economy</option></select>',
        '<template><select><option data-testid="economy">Economy</option></select></template>',
        '<select><option data-testid="economy">Economy<option data-testid="first">First</select>',
        '<select><div><option data-testid="economy">Economy</option></div></select>',
        # Only a longer name fits.
        '<select><option data-testid="economy-plus">Economy plus</option></select>',
    ],
)
def test_a_doubtful_option_is_not_suggested(dom):
    result = UIHealingAgent().heal_selector("#economy", dom, target_action="textContent")
    assert result["status"] in {"NEEDS_REVIEW", "AMBIGUOUS_MATCH"}
    assert (result["healed_selector"], result["code_replacement"]) == (None, "")


@pytest.mark.parametrize(
    "selector",
    [
        "locator(" + " " * 1990,
        "page.locator('a'" + ", " * 900,
        "(" * 1000 + ")" * 1000,
        "css=" * 500,
        "[" * 2000,
        "getByText('" + "\\" * 1900,
        ".row-3 " * 280 + ".x",
        "a>>" * 600 + "b",
    ],
)
def test_awkward_selectors_are_read_without_much_work(selector):
    agent = UIHealingAgent()
    dom = "<div class='row-3' id='q1'>" * 60 + "<b data-testid='x' class='title'>x</b>"
    assert agent.heal_selector(selector, dom)["status"] == "NEEDS_REVIEW"
    assert _count_calls(agent.heal_selector, selector, dom) < 100_000


@pytest.mark.parametrize("other", ["search history", "Advanced search", "RESEARCH"])
def test_exact_is_added_when_the_name_is_part_of_another_name(other):
    dom = f"{_PLAIN}<button>{other}</button>"
    agent = UIHealingAgent()
    result = agent.heal_selector("#search-btn", dom)

    assert result["status"] == "VERIFIED"
    assert result["healed_selector"] == "page.getByRole('button', { name: 'Search', exact: true })"
    assert agent.count_matches(result["healed_selector"], dom) == 1
    assert agent.count_matches("page.getByRole('button', { name: 'Search' })", dom) == 2


def test_exact_is_added_to_a_placeholder_that_is_part_of_another():
    dom = '<input placeholder="Origin"><input placeholder="Origin airport">'
    result = UIHealingAgent().heal_selector("#origin", dom, "", "fill('ATH')")

    assert result["status"] == "VERIFIED"
    assert result["healed_selector"] == "page.getByPlaceholder('Origin', { exact: true })"


def test_every_verified_locator_counts_one_element():
    """Pairs of buttons from many names: a suggestion always matches exactly one element of the snippet."""
    agent = UIHealingAgent()
    names = [html.escape(text, quote=False) for text in _NASTY_TEXTS] + ["Search", "search", "Search history", "Go"]
    verified = 0
    for first in names:
        for second in names:
            dom = f'<button>{first}</button><button aria-label="{second.replace(chr(34), "&quot;")}">x</button>'
            result = agent.heal_selector("#search-btn", dom)
            if result["verified"]:
                verified += 1
                assert agent.count_matches(result["healed_selector"], dom) == 1, dom
            else:
                assert result["healed_selector"] is None
    assert verified > 20


def _count_calls(function, *args) -> int:
    """How many functions, also built-in ones, run during a call: a measure of work that no slow machine changes."""
    calls = 0

    def count(_frame, event, _argument):
        nonlocal calls
        calls += event in {"call", "c_call"}

    before = sys.getprofile()
    sys.setprofile(count)
    try:
        function(*args)
    finally:
        sys.setprofile(before)
    return calls


_GROWING_SNIPPETS = {
    "buttons that carry the name, next to unsettled ones": lambda n: (
        "".join(f"<button>Search flights {i}</button>" for i in range(n)) + "<summary>Seat map</summary>" * n
    ),
    "buttons with other names, next to unsettled ones": lambda n: (
        "".join(f"<button>Seat {i}</button>" for i in range(n)) + "<summary>Seat map</summary>" * n
    ),
    "unsettled buttons only": lambda n: "<button><hr>search flights</button>" * n,
    "inputs in one label": lambda n: "<label>Search flights" + "<div>" * 50 + "<input>" * n,
    "test ids": lambda n: "".join(f"<b data-testid='search-flights-{i}'></b>" for i in range(n)),
    "declarations in one style": lambda n: f"<b id='search-flights' style='{'display:none;/**/' * n}'></b>",
}


@pytest.mark.parametrize("snippet_of", _GROWING_SNIPPETS.values(), ids=_GROWING_SNIPPETS)
def test_work_grows_in_step_with_the_snippet(snippet_of):
    small, large = (_count_calls(UIHealingAgent().heal_selector, "#search-flights", snippet_of(n)) for n in (60, 480))
    assert large < 8 * small * 1.25


@pytest.mark.parametrize("wrapper", ["<div>", "<div role='button'>", "<summary>", "<label>"])
def test_nesting_does_not_multiply_the_work(wrapper):
    content = "<b>x</b> " * 1000
    flat, nested = (
        _count_calls(UIHealingAgent().heal_selector, "#search", dom) for dom in (content, wrapper * 60 + content)
    )
    assert nested < 1.5 * flat


def test_many_names_beside_a_longer_name_do_not_multiply_the_work():
    dom = "<b id='aa-bb'></b>" + "".join(f"<b id='cc-{i}'></b>" for i in range(500))
    few, many = (
        _count_calls(
            UIHealingAgent().heal_selector, "#aa", dom, "\n".join(f"waiting for #aa{' ' * i}" for i in range(n))
        )
        for n in (1, 200)
    )
    assert many < 2 * few


def test_many_targets_do_not_multiply_the_work():
    dom = "<b id='aa-bb' class='title'></b>" * 500
    names = ["aa-bb" + "-aa" * (i % 20) + "-bb" * (i // 20) for i in range(200)]
    few, many = (
        _count_calls(UIHealingAgent().heal_selector, "#aa", dom, "\n".join(f"waiting for #{n}" for n in names[:count]))
        for count in (1, 200)
    )
    assert many < 2 * few


def test_a_snippet_is_read_once_and_a_new_one_is_read_again():
    agent = UIHealingAgent()
    dom = "<button>Search</button>" * 300
    first = _count_calls(agent.heal_selector, "#search", dom)
    assert _count_calls(agent.count_matches, "page.getByText('Search')", dom) < first / 10
    assert agent.count_matches("page.getByText('Search')", dom) == 300
    assert agent.count_matches("page.getByText('Search')", "<button>Search</button>") == 1
    assert agent.heal_selector("#search", "<button>Search</button>")["status"] == "VERIFIED"


def test_limits_of_kept_text_and_child_names():
    """Long texts and many child names stay cut at the same places."""
    exactly, longer = "x" * 400, "x" * 401
    agent = UIHealingAgent()
    assert agent.count_matches(f"page.getByText('{exactly}')", f"<p>{exactly}</p>") == 1
    assert agent.count_matches(f"page.getByText('{exactly}')", f"<p>{longer}</p>") == 0
    assert agent.count_matches("page.getByText('a b', { exact: true })", "<p>a <b> b</b></p>") == 1
    pictures = "<img alt='map'>" * 20
    # With 20 names the words are known; one more name and the button may have any name.
    assert agent.count_matches("page.getByRole('button', { name: 'Go' })", f"<button>{pictures}</button>") == 0
    assert agent.count_matches("page.getByRole('button', { name: 'Go' })", f"<button>{pictures}<img alt='x'></button>")
