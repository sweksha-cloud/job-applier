import re

import pytest

from applier.forms import THANKS


@pytest.mark.parametrize("text, sent", [
    ("Success\nThank you for submitting your application! We'll contact you if there are next steps.", True),   # Ashby
    ("Thank you for applying!", True),
    ("Submit application", False),
    ("Before submitting your application, please check your answers.", False),
])
def test_confirmation_wording(text, sent):
    assert bool(re.search(THANKS, text, re.I)) == sent
