from carreras.fetching import RobotsRules

SPORTMANIACS = """
User-agent: *
Disallow: /app
Disallow: /es/app
Disallow: /es/races/*/*/results
"""

GOTRAIL = """
User-agent: *
Disallow: /*?period=
Disallow: /es/map/

User-agent: ShapBot
Disallow: /*?
"""

DEPORTICKET = """
User-agent: GPTBot
Disallow: /

User-agent: ClaudeBot
Disallow: /

User-agent: *
Allow: /
"""


def test_prefix_and_wildcards():
    r = RobotsRules.parse(SPORTMANIACS)
    assert r.allowed("/es/races")
    assert r.allowed("/es/races?page=3")
    assert r.allowed("/es/races/carrera-x")
    assert not r.allowed("/es/app/search-races-by-form")
    assert not r.allowed("/es/races/carrera-x/123/results")


def test_query_wildcard_and_other_agents_ignored():
    r = RobotsRules.parse(GOTRAIL)
    assert r.allowed("/calendario-montana/espana/madrid?page=2")
    assert not r.allowed("/calendario-montana/espana/madrid?period=2027-01")
    assert not r.allowed("/es/map/")


def test_specific_agent_groups_do_not_apply_to_us():
    r = RobotsRules.parse(DEPORTICKET)
    assert r.allowed("/")
    assert r.allowed("/eventos")


def test_longest_match_wins_and_end_anchor():
    r = RobotsRules.parse("User-agent: *\nDisallow: /a\nAllow: /a/b\nDisallow: /*.pdf$\n")
    assert not r.allowed("/a/x")
    assert r.allowed("/a/b/c")
    assert not r.allowed("/doc.pdf")
    assert r.allowed("/doc.pdf?x=1")


def test_empty_robots_allows_everything():
    assert RobotsRules.parse("").allowed("/anything")
