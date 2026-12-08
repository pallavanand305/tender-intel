import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tender_intel.ingestion.base import _path_disallowed  # noqa: E402

ROBOTS = """
User-agent: *
Disallow: /all-bids-data
Allow: /showbidDocument

User-agent: Googlebot
Disallow: /
"""


def test_disallow_matches_our_agent():
    assert _path_disallowed(ROBOTS, "/all-bids-data")
    assert _path_disallowed(ROBOTS, "/all-bids-data?page=2")


def test_allow_overrides_shorter_disallow():
    assert not _path_disallowed(ROBOTS, "/showbidDocument/123")


def test_other_paths_allowed():
    assert not _path_disallowed(ROBOTS, "/")


def test_query_string_is_not_a_path():
    # robots rules apply to the path only; ?page=2 must not defeat a Disallow.
    assert _path_disallowed(ROBOTS, "/all-bids-data?payload=%7B%22page%22%3A2%7D")


def test_star_group_applies_to_a_named_bot():
    # A product token crawler follows the "*" group, so the first User-agent must apply.
    assert _path_disallowed(ROBOTS, "/all-bids-data", agent="TenderIntelBot")


def test_user_agent_case_is_irrelevant():
    assert _path_disallowed(ROBOTS, "/x", agent="googlebot")
